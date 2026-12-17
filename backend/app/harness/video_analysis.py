"""One durable authorization per reference version and paid attempt."""

import logging
from io import BytesIO
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, projects, research
from app.auth import DB, Account, log_event, membership, require_editor
from app.harness import paid
from app.harness.analysis_schema import Confirm, Dashboard, Report, RunView, Start
from app.integrations import video_analysis as provider
from app.integrations.storage import StorageAdapter
from app.models import (
    AnalysisRun,
    AssetVersion,
    ResearchItem,
    now,
)

router = APIRouter(tags=["video-analysis"])
logger = logging.getLogger(__name__)
SKILL_VERSION = "video-analysis@1"
PATH = "/research-items/{item_id}/video-analysis"
QUEUE_TTL = paid.QUEUE_TTL
RUN_TTL = paid.RUN_TTL


def _settings() -> provider.ModelSettings | None:
    try:
        return provider.ModelSettings()
    except (ValueError, OSError):
        return None


def _check_inline_size(media: AssetVersion) -> None:
    # The external provider only accepts inline base64 JSON. Never send the Web proxy.
    if media.size_bytes > provider.MAX_INLINE_MP4:
        raise HTTPException(413, "外部分析仅接受 32 MiB 内的参考片。请另行上传压缩版。")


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
    paid.lock_editor(db, pid, member.user_id)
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
    _check_inline_size(media)
    config = _settings()
    paid.check_quote(
        config, data.approved_provider, data.approved_model, data.approved_reserve_cents
    )
    paid.ensure_idle(db, pid, AnalysisRun)
    assert config is not None
    run_id = uuid4()
    allocation = projects.reserve(
        db, member, f"analysis:{run_id}", config.reserve_cents, kind="analysis"
    )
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
    paid.lock_editor(db, run.project_id, member.user_id)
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


def execute(db: Session, store: StorageAdapter, run_id: UUID) -> None:
    def prepare(run: AnalysisRun):
        config = _settings()
        paid.check_quote(config, run.provider, run.model, run.reserve_cents)
        item = db.get_one(ResearchItem, run.item_id)
        media = _reference(db, item, run.asset_version_id)
        if (
            item.project_id != run.project_id
            or media.sha256 != run.asset_sha256
            or run.skill_version != SKILL_VERSION
        ):
            raise HTTPException(409, "参考片或执行版本已变动。")
        _check_inline_size(media)
        with BytesIO() as inline:
            assets.copy_original(store, media, inline)
            data, duration = inline.getvalue(), media.duration_ms
        return (
            lambda: provider.analyze(data, duration, config),
            lambda raw: Report.model_validate(raw).checked(duration),
        )

    def save(run: AnalysisRun, report: dict) -> None:
        run.report = report

    paid.execute(db, AnalysisRun, run_id, prepare, save)


def recover(db: Session) -> list[UUID]:
    return paid.recover(db, AnalysisRun, now())
