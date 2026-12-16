"""One durable authorization per reference version and paid attempt."""

import logging
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, projects, research
from app.auth import DB, Account, log_event, membership, require_editor
from app.harness.analysis_schema import Confirm, Dashboard, Report, RunView, Start
from app.integrations import video_analysis as provider
from app.integrations.storage import StorageAdapter
from app.models import (
    AnalysisRun,
    AssetVersion,
    CostEntry,
    Member,
    ResearchItem,
    Reservation,
    User,
    now,
)

router = APIRouter(tags=["video-analysis"])
logger = logging.getLogger(__name__)
SKILL_VERSION = "video-analysis@1"
PATH = "/research-items/{item_id}/video-analysis"
QUEUE_TTL = timedelta(minutes=15)
RUN_TTL = timedelta(minutes=5)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def _settings() -> provider.ModelSettings | None:
    try:
        return provider.ModelSettings()
    except (ValueError, OSError):
        return None


def _reference(db: Session, item: ResearchItem, version_id: UUID) -> AssetVersion:
    if not item.asset_version_id:
        raise HTTPException(409, "waiting_input · 请先上传并绑定参考 MP4。")
    if item.asset_version_id != version_id:
        raise HTTPException(409, "原片版本不一致。请重新选择。")
    asset, version = assets.preview_version(db, version_id)
    if (
        asset.project_id != item.project_id
        or asset.scope != "reference_only"
        or not item.source_url
        or asset.reference_url != item.source_url
    ):
        raise HTTPException(409, "素材归属或来源与登记信息不一致。")
    return version


def _lock_editor(db: Session, pid: UUID, uid: UUID) -> None:
    # A projection forces a fresh permissions read after file I/O. Lock until commit.
    active = db.scalar(
        select(Member.user_id)
        .join(User, User.id == Member.user_id)
        .where(
            Member.project_id == pid,
            Member.user_id == uid,
            Member.role.in_(("admin", "editor")),
            User.active,
        )
        .with_for_update(read=True)
    )
    if active is None:
        raise HTTPException(403, "发起人的项目权限已撤销。")


@router.get(PATH)
def history(
    item_id: UUID,
    db: DB,
    account: Account,
    response: Response,
    offset: research.Offset = 0,
    limit: research.Limit = 10,
) -> Dashboard:
    item, member = research.accessible_item(db, account, item_id)
    response.headers["Cache-Control"] = "private, no-store"
    config = _settings()
    query = (
        select(AnalysisRun)
        .where(
            AnalysisRun.item_id == item.id,
            AnalysisRun.project_id == member.project_id,
            AnalysisRun.asset_version_id == item.asset_version_id,
        )
        .order_by(AnalysisRun.created_at.desc(), AnalysisRun.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return Dashboard(
        configured=bool(config and config.configured),
        provider="swanyo",
        model=config.name if config else "",
        reserve_cents=config.reserve_cents if config else 0,
        budget=projects.read_summary(db, member),
        runs=[RunView.model_validate(row) for row in db.scalars(query)],
    )


def enqueue(run_id: UUID) -> None:
    from app.workers.tasks import analyze_video

    try:
        analyze_video.apply_async(args=[str(run_id)], retry=False)
    except Exception:
        # The row was committed before dispatch. Only requeue unclaimed rows.
        logger.warning("Video analysis %s remains queued. Check broker availability.", run_id)


@router.post(PATH, status_code=202)
def start(
    item_id: UUID, data: Start, background: BackgroundTasks, db: DB, account: Account
) -> RunView:
    item, member = research.accessible_item(db, account, item_id)
    require_editor(member)
    pid = member.project_id
    projects.budget_row(db, pid)
    _lock_editor(db, pid, member.user_id)
    rows = select(AnalysisRun).where(AnalysisRun.project_id == pid)
    prior = db.scalar(rows.where(AnalysisRun.request_key == data.request_key))
    if prior:
        if (
            prior.item_id != item_id
            or prior.actor_id != member.user_id
            or prior.asset_version_id != data.asset_version_id
            or prior.provider != data.approved_provider
            or prior.model != data.approved_model
            or prior.reserve_cents != data.approved_reserve_cents
        ):
            raise HTTPException(409, "请求编号已用于不同的拆解或授权。")
        return RunView.model_validate(prior)
    media = _reference(db, item, data.asset_version_id)
    config = _settings()
    if not config or not config.configured:
        raise HTTPException(503, "服务端未配置视频模型或单次预留金额。")
    if (
        data.approved_model != config.name
        or data.approved_provider != config.provider
        or data.approved_reserve_cents != config.reserve_cents
    ):
        raise HTTPException(409, "模型或预留金额已变更。请重新确认本次授权。")
    if db.scalar(rows.where(AnalysisRun.status.in_(("queued", "running")))):
        raise HTTPException(409, "项目已有拆解任务排队或运行中。")
    run_id = uuid4()
    allocation = projects.reserve(db, member, f"analysis:{run_id}", config.reserve_cents)
    run = AnalysisRun(
        id=run_id,
        project_id=pid,
        actor_id=member.user_id,
        item_id=item_id,
        asset_version_id=media.id,
        asset_sha256=media.sha256,
        request_key=data.request_key,
        status="queued",
        skill_version=SKILL_VERSION,
        model=config.name,
        provider=config.provider,
        reserve_cents=config.reserve_cents,
        reservation_id=allocation.id,
    )
    db.add(run)
    log_event(
        db,
        member,
        "analysis.authorized",
        run_id,
        asset_version_id=str(media.id),
        item_id=str(item_id),
        model=config.name,
        provider=config.provider,
        reserve_cents=config.reserve_cents,
        allow_external=True,
    )
    db.flush()
    # The function-scoped transaction commits before Starlette runs the background callback.
    background.add_task(enqueue, run_id)
    return RunView.model_validate(run)


@router.post("/video-analysis/{run_id}/confirm")
def confirm(run_id: UUID, data: Confirm, db: DB, account: Account) -> RunView:
    run = db.get(AnalysisRun, run_id, with_for_update=True)
    if not run:
        raise HTTPException(404, "拆解不可访问。")
    member = membership(run.project_id, db, account)
    _lock_editor(db, run.project_id, member.user_id)
    if run.status == "confirmed" and run.confirmed_report == data.report.model_dump():
        return RunView.model_validate(run)
    if run.status != "waiting_review" or not run.report:
        raise HTTPException(409, "仅可锁定待审拆解。")
    item = db.get_one(ResearchItem, run.item_id)
    media = _reference(db, item, run.asset_version_id)
    if item.project_id != run.project_id or run.asset_sha256 != media.sha256:
        raise HTTPException(409, "参考素材已变动。")
    try:
        run.confirmed_report = data.report.checked(media.duration_ms)
    except ValueError as exc:
        raise HTTPException(422, "请核对镜头时间。完整覆盖参考片。") from exc
    run.status = "confirmed"
    run.confirmed_by = member.user_id
    run.confirmed_at = now()
    log_event(db, member, "analysis.confirmed", run.id, revised=run.report != run.confirmed_report)
    return RunView.model_validate(run)


def _locked(db: Session, run_id: UUID, status: str) -> AnalysisRun | None:
    # Always acquire the shared project budget lock before the run lock.
    pid = db.scalar(select(AnalysisRun.project_id).where(AnalysisRun.id == run_id))
    if not pid:
        return None
    projects.budget_row(db, pid)
    return db.scalar(
        select(AnalysisRun)
        .where(AnalysisRun.id == run_id, AnalysisRun.status == status)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _actor(run: AnalysisRun) -> Member:
    # For auditing only. Permission is checked separately before release of any media.
    return Member(project_id=run.project_id, user_id=run.actor_id)


def _not_sent(db: Session, run: AnalysisRun, reason: str) -> None:
    db.get_one(Reservation, run.reservation_id).released = True
    run.status, run.error = "failed", reason
    log_event(db, _actor(run), "analysis.not_sent", run.id, reason=reason)


def _prepare(db: Session, store: StorageAdapter, run: AnalysisRun):
    member = db.get(Member, (run.project_id, run.actor_id))
    user = db.get(User, run.actor_id)
    if not member or not user or not user.active or member.role not in ("admin", "editor"):
        raise HTTPException(403, "发起人的项目权限已撤销。")
    config = _settings()
    if (
        not config
        or not config.configured
        or config.provider != run.provider
        or config.name != run.model
        or config.reserve_cents != run.reserve_cents
        or run.skill_version != SKILL_VERSION
    ):
        raise HTTPException(409, "模型配置已变动。请重新授权。")
    item = db.get_one(ResearchItem, run.item_id)
    media = _reference(db, item, run.asset_version_id)
    reservation = db.get_one(Reservation, run.reservation_id)
    balance = projects.read_summary(db, member)
    if (
        item.project_id != run.project_id
        or media.sha256 != run.asset_sha256
        or reservation.released
        or reservation.project_id != run.project_id
        or reservation.amount_cents != run.reserve_cents
        or balance.pending_count
        or balance.limit_cents < balance.reserved_cents + balance.confirmed_cents
    ):
        raise HTTPException(409, "参考片或可用预算发生变化。")
    return config, assets.read_original(store, media), media.duration_ms


def _record(
    db: Session, run: AnalysisRun, usage: dict, error: str | None, report: dict | None
) -> None:
    # The provider's USD receipt is evidence, never an inferred CNY settlement.
    run.usage = usage
    evidence = f"拆解 {run.id} · tokens {usage.get('total_tokens') or '待核实'}"
    if usage.get("amount_usd") is not None:
        evidence += f" · USD {usage['amount_usd']}"
    charge = CostEntry(
        project_id=run.project_id,
        actor_id=run.actor_id,
        event_key=f"analysis:{run.id}",
        tool=run.model,
        evidence=evidence[:128],
        amount_cents=None,
    )
    db.add(charge)
    db.flush()
    run.charge_id = charge.id
    run.report, run.error = report, error
    run.status = "waiting_review" if report else "needs_reconciliation"
    log_event(db, _actor(run), "charge.recorded", charge.id, run_id=str(run.id))
    log_event(db, _actor(run), "analysis." + run.status, run.id, charge_id=str(charge.id))


def execute(db: Session, store: StorageAdapter, run_id: UUID) -> None:
    run = _locked(db, run_id, "queued")
    if not run:
        return
    try:
        if _utc(run.created_at) + QUEUE_TTL <= now():
            raise HTTPException(409, "排队授权已过期。")
        config, data, duration = _prepare(db, store, run)
        _lock_editor(db, run.project_id, run.actor_id)
        if _utc(run.created_at) + QUEUE_TTL <= now():
            raise HTTPException(409, "排队授权已过期。")
    except HTTPException as exc:
        _not_sent(db, run, f"未外发 · {exc.detail}")
        db.commit()
        return

    run.status, run.started_at = "running", now()
    log_event(db, _actor(run), "analysis.started", run_id)
    # This is the point of no automatic resubmission. Hold no DB locks across HTTPS.
    db.commit()
    report, error, usage, sent = None, None, {}, True
    try:
        raw, usage = provider.analyze(data, duration, config)
        report = Report.model_validate(raw).checked(duration)
    except provider.CreativeAIError as exc:
        sent, usage, error = exc.submitted, exc.usage, str(exc)
    except ValueError:
        error = "模型报告未通过字段或时间校验。需核实费用。"
    except Exception:
        # Never persist exception text, URLs, prompts or raw provider payloads.
        error = "外部请求状态未知。需核实费用。"
    run = _locked(db, run_id, "running")
    if not run:
        return
    if not sent:
        _not_sent(db, run, error or "请求未发出。")
    else:
        _record(db, run, usage, error, report)
    db.commit()


def recover(db: Session) -> list[UUID]:
    """Redispatch only unclaimed work. A lost paid attempt can only go to reconciliation."""
    current = now()
    candidates = db.execute(
        select(AnalysisRun.id, AnalysisRun.status)
        .where(
            (
                (AnalysisRun.status == "queued")
                & (AnalysisRun.created_at < current - timedelta(minutes=1))
            )
            | ((AnalysisRun.status == "running") & (AnalysisRun.started_at < current - RUN_TTL))
        )
        .order_by(AnalysisRun.project_id)
    ).all()
    unclaimed = []
    for rid, status in candidates:
        run = _locked(db, rid, status)
        if not run:
            continue
        if status == "running":
            _record(db, run, {}, "执行超时。外发结果未知。请先核实费用。", None)
        elif _utc(run.created_at) + QUEUE_TTL <= current:
            _not_sent(db, run, "排队授权已过期。未外发。")
        else:
            unclaimed.append(rid)
    db.commit()
    return unclaimed
