"""Confirmed reference structure -> project-specific, versioned shooting script."""

import logging
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, projects, research
from app.auth import DB, Account, log_event, membership, require_editor
from app.harness import paid
from app.harness.story_schema import (
    LockScript,
    Plan,
    Revision,
    StoryPage,
    StoryStart,
    StoryView,
    VersionView,
    conflicting_claims,
    review,
)
from app.integrations import storyboard as provider
from app.models import AnalysisRun, Member, Project, ScriptVersion, StoryboardRun, now

router = APIRouter(tags=["script-storyboard"])
PATH = "/video-analysis/{analysis_id}/storyboards"
VERSIONS = "/storyboards/{run_id}/versions"
SKILL_VERSION = "script-storyboard@1"
logger = logging.getLogger(__name__)


def _settings() -> provider.ScriptSettings | None:
    try:
        return provider.ScriptSettings()
    except (ValueError, OSError):
        return None


def _analysis(db: Session, analysis_id: UUID, account: Account) -> tuple[AnalysisRun, Member]:
    analysis = db.get(AnalysisRun, analysis_id)
    if analysis is None:
        raise HTTPException(404, "拆解不可访问。")
    member = membership(analysis.project_id, db, account)
    if analysis.status != "confirmed" or not analysis.confirmed_report:
        raise HTTPException(409, "请先人工核实并锁定参考拆解。")
    return analysis, member


def _inputs(db: Session, run: StoryboardRun) -> tuple[AnalysisRun, list[dict]]:
    analysis = db.get(AnalysisRun, run.analysis_id)
    if (
        not analysis
        or analysis.project_id != run.project_id
        or analysis.status != "confirmed"
        or not analysis.confirmed_report
    ):
        raise HTTPException(409, "已锁定的拆解不可用。")
    project = db.get_one(Project, run.project_id)
    if (
        project.product != run.brief["product"]
        or project.claims != run.brief["claims"]
        or project.banned_words != run.brief["forbidden"]
    ):
        raise HTTPException(409, "商品信息与项目不一致。请重新核实卖点与禁词。")
    if conflicting_claims(run.brief):
        raise HTTPException(422, "项目卖点包含禁词。请先核对商品资料。")
    pool = []
    for ident in run.asset_version_ids:
        asset, version = assets.preview_version(db, UUID(ident))
        if asset.project_id != run.project_id or asset.scope not in (
            "internal_original",
            "licensed_editable",
        ):
            raise HTTPException(422, "请选择本项目的自有或授权可编辑素材。")
        if version.id == analysis.asset_version_id or version.sha256 == analysis.asset_sha256:
            raise HTTPException(422, "实拍素材与结构参考片相同。请选择其他授权素材。")
        pool.append({"version_id": ident, "name": asset.name, "duration_ms": version.duration_ms})
    # Targets are integer seconds and a plan allows at most 60 shots of >= 500 ms.
    if any(a["duration_ms"] < 500 for a in pool):
        raise HTTPException(422, "请移除短于 500 毫秒的素材。")
    if max(a["duration_ms"] for a in pool) * 60 < run.brief["duration_sec"] * 1000:
        raise HTTPException(422, "60 镜内无法达到目标时长。请选择更长的素材或缩短成片。")
    return analysis, pool


def _versions(run_id: UUID):
    return (
        select(ScriptVersion)
        .where(ScriptVersion.run_id == run_id)
        .order_by(ScriptVersion.version.desc())
    )


def _view(db: Session, run: StoryboardRun) -> StoryView:
    latest = db.scalar(_versions(run.id).limit(1))
    result = StoryView.model_validate(run)
    if latest:
        result.latest = VersionView.model_validate(latest)
    return result


@router.get(PATH)
def history(
    analysis_id: UUID,
    db: DB,
    account: Account,
    response: Response,
    offset: research.Offset = 0,
    limit: research.Limit = 10,
) -> StoryPage:
    _, member = _analysis(db, analysis_id, account)
    response.headers["Cache-Control"] = "private, no-store"
    config = _settings()
    rows = (
        select(StoryboardRun)
        .where(
            StoryboardRun.analysis_id == analysis_id, StoryboardRun.project_id == member.project_id
        )
        .order_by(StoryboardRun.created_at.desc(), StoryboardRun.id.desc())
        .offset(offset)
        .limit(limit)
    )
    return StoryPage(
        configured=bool(config and config.configured),
        provider="swanyo",
        model=config.name if config else "",
        reserve_cents=config.reserve_cents if config else 0,
        budget=projects.read_summary(db, member),
        runs=[_view(db, run) for run in db.scalars(rows)],
    )


def enqueue(run_id: UUID) -> None:
    from app.workers.tasks import generate_storyboard

    try:
        generate_storyboard.apply_async(args=[str(run_id)], retry=False)
    except Exception:
        logger.warning("Storyboard %s remains queued. Check broker availability.", run_id)


@router.post(PATH, status_code=202)
def start(
    analysis_id: UUID, data: StoryStart, background: BackgroundTasks, db: DB, account: Account
) -> StoryView:
    _, member = _analysis(db, analysis_id, account)
    require_editor(member)
    pid = member.project_id
    projects.budget_row(db, pid)
    paid.lock_editor(db, pid, member.user_id)
    snapshot = dict(
        analysis_id=analysis_id,
        actor_id=member.user_id,
        brief=data.brief.model_dump(),
        asset_version_ids=[str(x) for x in data.asset_version_ids],
        model=data.approved_model,
        provider=data.approved_provider,
        reserve_cents=data.approved_reserve_cents,
    )
    prior = db.scalar(
        select(StoryboardRun).where(
            StoryboardRun.project_id == pid, StoryboardRun.request_key == data.request_key
        )
    )
    if prior:
        if any(getattr(prior, k) != v for k, v in snapshot.items()):
            raise HTTPException(409, "请求编号已用于不同的分镜授权。")
        return _view(db, prior)

    paid.check_quote(
        _settings(), data.approved_provider, data.approved_model, data.approved_reserve_cents
    )
    paid.ensure_idle(db, pid, StoryboardRun)
    run = StoryboardRun(
        id=uuid4(),
        project_id=pid,
        skill_version=SKILL_VERSION,
        request_key=data.request_key,
        status="queued",
        **snapshot,
    )
    _inputs(db, run)
    reservation = projects.reserve(
        db, member, f"storyboard:{run.id}", run.reserve_cents, kind="storyboard"
    )
    run.reservation_id = reservation.id
    db.add(run)
    log_event(
        db,
        member,
        "storyboard.authorized",
        run.id,
        analysis_id=str(analysis_id),
        model=run.model,
        provider=run.provider,
        reserve_cents=run.reserve_cents,
        brief_confirmed=True,
        allow_external=True,
    )
    db.flush()
    background.add_task(enqueue, run.id)
    return _view(db, run)


def _checked(plan: Plan, brief: dict, analysis: AnalysisRun, pool: list[dict]) -> list[str]:
    plan.validate_bindings(brief, analysis.confirmed_report, pool)
    return review(plan, brief, [analysis.report, analysis.confirmed_report], pool)


def _append(
    db: Session,
    run: StoryboardRun,
    actor: UUID,
    request_key: UUID,
    version: int,
    plan: Plan,
    issues: list[str],
) -> ScriptVersion:
    row = ScriptVersion(
        id=uuid4(),
        run_id=run.id,
        actor_id=actor,
        request_key=request_key,
        version=version,
        shots=plan.model_dump(mode="json", include={"shots"})["shots"],
        issues=issues,
    )
    db.add(row)
    log_event(
        db,
        Member(project_id=run.project_id, user_id=actor),
        "script.saved",
        row.id,
        run_id=str(run.id),
        version=version,
        issue_count=len(issues),
    )
    return row


def execute(db: Session, run_id: UUID) -> None:
    def prepare(run: StoryboardRun):
        config = _settings()
        paid.check_quote(config, run.provider, run.model, run.reserve_cents)
        if run.skill_version != SKILL_VERSION:
            raise HTTPException(409, "执行版本已变动。请重新授权。")
        analysis, pool = _inputs(db, run)
        brief, report, original = run.brief, analysis.confirmed_report, analysis.report

        def validate(raw: dict) -> tuple[Plan, list[str]]:
            plan = Plan.model_validate(raw)
            plan.validate_bindings(brief, report, pool)
            return plan, review(plan, brief, [original, report], pool)

        return lambda: provider.generate(brief, report, pool, config), validate

    def save(run: StoryboardRun, result: tuple[Plan, list[str]]) -> None:
        _append(db, run, run.actor_id, run.request_key, 1, *result)

    paid.execute(db, StoryboardRun, run_id, prepare, save)


def recover(db: Session) -> list[UUID]:
    return paid.recover(db, StoryboardRun, now())


def _access(
    db: Session, account: Account, run_id: UUID, *, edit: bool
) -> tuple[StoryboardRun, Member]:
    run = db.get(StoryboardRun, run_id, with_for_update=edit)
    if run is None:
        raise HTTPException(404, "分镜不可访问。")
    member = membership(run.project_id, db, account)
    if edit:
        paid.lock_editor(db, run.project_id, member.user_id)
    return run, member


@router.get(VERSIONS)
def versions(
    run_id: UUID,
    db: DB,
    account: Account,
    response: Response,
    offset: research.Offset = 0,
    limit: research.Limit = 10,
) -> list[VersionView]:
    _access(db, account, run_id, edit=False)
    response.headers["Cache-Control"] = "private, no-store"
    return [
        VersionView.model_validate(v)
        for v in db.scalars(_versions(run_id).offset(offset).limit(limit))
    ]


@router.post(VERSIONS)
def revise(run_id: UUID, data: Revision, db: DB, account: Account) -> VersionView:
    run, member = _access(db, account, run_id, edit=True)
    previous = db.scalar(
        select(ScriptVersion).where(
            ScriptVersion.run_id == run.id, ScriptVersion.request_key == data.request_key
        )
    )
    if previous:
        if (
            previous.actor_id != member.user_id
            or previous.version != data.previous_version + 1
            or previous.shots != data.model_dump(mode="json")["shots"]
        ):
            raise HTTPException(409, "请求编号已用于其他分镜版本。")
        return VersionView.model_validate(previous)
    latest = db.scalar(_versions(run.id).limit(1))
    if run.status != "waiting_review" or not latest or latest.version != data.previous_version:
        raise HTTPException(409, "仅能基于待审的最新版本另存。请刷新后核对。")
    analysis, pool = _inputs(db, run)
    try:
        issues = _checked(data, run.brief, analysis, pool)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    row = _append(db, run, member.user_id, data.request_key, latest.version + 1, data, issues)
    db.flush()
    return VersionView.model_validate(row)


@router.post("/storyboards/{run_id}/confirm")
def confirm(run_id: UUID, data: LockScript, db: DB, account: Account) -> StoryView:
    run, member = _access(db, account, run_id, edit=True)
    latest = db.scalar(_versions(run_id).limit(1))
    if not data.confirmed:
        raise HTTPException(422, "须人工确认分镜。")
    if not latest or data.version_id != latest.id:
        raise HTTPException(409, "请选择最新版本。")
    if run.status == "confirmed":
        return _view(db, run)
    if run.status != "waiting_review":
        raise HTTPException(409, "仅可锁定待审分镜。")
    analysis, pool = _inputs(db, run)
    try:
        issues = _checked(Plan(shots=latest.shots), run.brief, analysis, pool)
    except ValueError as exc:
        raise HTTPException(409, "分镜或素材已变动。请重新核对。") from exc
    if issues:
        raise HTTPException(409, "请处理分镜问题后再锁稿。")
    run.status, run.confirmed_by, run.confirmed_at = "confirmed", member.user_id, now()
    log_event(db, member, "storyboard.confirmed", run.id, version_id=str(latest.id))
    db.flush()
    return _view(db, run)


def locked_version(db: Session, run: StoryboardRun, version_id: UUID) -> ScriptVersion:
    """Production can only consume the exact current, reviewed script."""
    if run.status != "confirmed" or not run.confirmed_by or not run.confirmed_at:
        raise HTTPException(409, "请先人工锁定分镜。")
    latest = db.scalar(_versions(run.id).limit(1))
    if not latest or latest.id != version_id or latest.issues:
        raise HTTPException(409, "请选择当前任务已锁定的版本。")
    analysis, pool = _inputs(db, run)
    try:
        issues = _checked(Plan(shots=latest.shots), run.brief, analysis, pool)
    except ValueError as exc:
        raise HTTPException(409, "分镜或授权素材已变更。") from exc
    if issues:
        raise HTTPException(409, "分镜未通过制作前复核。")
    return latest
