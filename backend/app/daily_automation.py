"""Project-scoped morning brief and explicit human approvals."""

from datetime import date, datetime, timedelta
from hashlib import sha256
from typing import Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict, Field, StrictBool
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app import projects
from app.auth import DB, Access, log_event, require_editor
from app.daily_config import DailyAutomationConfig, rules
from app.harness import daily_automation as engine
from app.harness import daily_budget, media_proxy, orchestrator
from app.harness.orchestration_inputs import Authorization, Command, GateResolution, Input
from app.models import (
    Asset,
    AssetVersion,
    AuditEvent,
    OrchestratorRun,
    Project,
    ResearchItem,
    TrackAMix,
    TrackARun,
)
from app.models import DailyAutomationBatch as Batch
from app.orchestrator import RuntimeServices

router = APIRouter(prefix="/projects/{project_id}/daily-automation", tags=["daily automation"])


class DailyBatchView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    batch_date: date
    slot_index: int
    trigger_mode: str
    status: str
    acquisition_status: str
    fetched_count: int
    new_research_count: int
    proxies_queued: int
    runs_created: int
    created_at: datetime
    updated_at: datetime
    batch_key: str = ""
    warnings: list[str] = []
    go_pilot: int = 0
    proxies_ready: int = 0
    proxies_failed: int = 0
    mix_queued: int = 0
    mix_waiting_review: int = 0
    mix_failed: int = 0
    mix_rendered: int = 0
    mix_skipped_reason: str | None = None


def batch_view(row, ready=None, failed=None):
    view = DailyBatchView.model_validate(row)
    view.batch_key = f"daily:{row.batch_date}:{row.slot_index}"
    view.warnings = row.summary_json.get("warnings", [])
    view.mix_skipped_reason = row.summary_json.get("mix_skipped_reason")
    view.go_pilot = row.summary_json.get("go_pilot", 0)
    view.proxies_ready = sum(i in (ready or set()) for i in row.summary_json.get("proxy_ids", []))
    view.proxies_failed = sum(i in (failed or set()) for i in row.summary_json.get("proxy_ids", []))
    if view.proxies_failed:
        view.warnings = [*view.warnings, f"{view.proxies_failed} 条代理生成失败。请在素材页重试。"]
    return view


class DailyPending(BaseModel):
    run_id: UUID
    step_id: UUID
    step: str
    gate: str
    goal: str
    reason: str
    source_url: str | None
    recommendation: str | None
    evidence: dict | None
    estimated_reserve_cents: int
    daily: bool


class DailyPendingMix(BaseModel):
    mix_id: UUID
    run_id: UUID
    research_item_id: UUID
    ref_asset_id: UUID
    label: str
    status: Literal[
        "queued", "rendering", "waiting_review", "failed", "approved", "changes_requested"
    ]
    created_at: datetime
    batch_date: date
    batch_id: UUID
    error: str | None


def _mixes(pid):
    m = TrackAMix
    return (
        select(
            m.id.label("mix_id"),
            m.run_id,
            TrackARun.item_id.label("research_item_id"),
            Asset.id.label("ref_asset_id"),
            Asset.name,
            TrackARun.version.label("template"),
            m.version,
            m.status,
            m.review_decision,
            m.created_at,
            Batch.batch_date,
            Batch.id.label("batch_id"),
            m.error,
        )
        .select_from(m)
        .join(Batch, Batch.id == m.daily_batch_id)
        .join(TrackARun, TrackARun.id == m.run_id)
        .join(ResearchItem, ResearchItem.id == TrackARun.item_id)
        .join(AssetVersion, AssetVersion.id == TrackARun.asset_version_id)
        .join(Asset, Asset.id == AssetVersion.asset_id)
        .where(
            m.project_id == pid,
            Batch.project_id == pid,
            ResearchItem.project_id == pid,
            Asset.project_id == pid,
            Asset.scope == "reference_only",
        )
    )


def _mix_view(row):
    status = row.review_decision or ("rendering" if row.status == "running" else row.status)
    return DailyPendingMix.model_validate(
        {
            **row._mapping,
            "status": status,
            "label": f"{row.name} · 预检 v{row.template} · 成片 v{row.version}",
        }
    )


@router.get("/mixes/{mix_id}")
def locate_mix(mix_id: UUID, db: DB, member: Access) -> DailyPendingMix:
    row = db.execute(_mixes(member.project_id).where(TrackAMix.id == mix_id)).one_or_none()
    if not row:
        raise HTTPException(404, "未找到本项目的自动混剪版本。")
    return _mix_view(row)


class DailyBrief(BaseModel):
    date_local: date
    config: DailyAutomationConfig
    latest: DailyBatchView | None
    history: list[DailyBatchView]
    pending: list[DailyPending]
    pending_mixes: list[DailyPendingMix] = Field(default_factory=list)
    failed_mixes: list[DailyPendingMix] = Field(default_factory=list)
    new_item_ids: list[UUID]
    remaining_daily_cents: int
    available_cents: int


def estimate(ctx):
    wait = ctx["waiting"]
    if wait["gate"] == "BUDGET":
        return wait.get("quote", {}).get("reserve_cents", 0)
    if wait["step"] != "trend_validation":
        return 0
    for step in ctx["plan"][1:]:
        if step["key"] in ("analysis", "planner"):
            return ctx["models"][step["slot"]]["reserve_cents"]
    return 0


def pending(db, pid):
    runs = list(
        db.scalars(
            select(OrchestratorRun)
            .filter_by(project_id=pid, status="waiting_gate")
            .where(OrchestratorRun.request_key.is_not(None))
            .order_by(OrchestratorRun.updated_at.desc())
        )
    )
    sources = {
        UUID(i) for r in runs if (i := r.context_json.get("source", {}).get("research_item_id"))
    }
    urls = {
        str(k): url
        for k, url in db.execute(
            select(ResearchItem.id, ResearchItem.source_url)
            .filter_by(project_id=pid)
            .where(ResearchItem.id.in_(sources))
        )
    }
    groups = {}

    def priority(run):
        ctx = run.context_json
        group = ctx.get("daily_batch_id", str(run.id))
        return groups.setdefault(group, len(groups)), ctx.get("daily_score", {}).get(
            "viral_rank"
        ) or float("inf")

    for run in sorted(runs, key=priority):
        ctx = run.context_json
        wait = ctx.get("waiting")
        if not wait:
            continue
        card = ctx.get("trend_validation")
        yield DailyPending(
            run_id=run.id,
            step_id=wait["step_id"],
            step=wait["step"],
            gate=run.current_gate,
            reason=wait["reason"],
            goal=run.goal,
            source_url=urls.get(ctx["source"]["research_item_id"]),
            recommendation=card["recommendation"] if card else None,
            evidence=card,
            estimated_reserve_cents=estimate(ctx),
            daily=bool(ctx.get("daily_batch_id")),
        )


@router.get("/brief")
def brief(db: DB, member: Access) -> DailyBrief:
    pid = member.project_id
    day = engine.today()
    pack = db.get_one(Project, pid).pack_config
    rows = list(
        db.scalars(
            select(Batch)
            .filter_by(project_id=pid)
            .where(Batch.batch_date.between(day - timedelta(days=6), day))
            .order_by(Batch.batch_date.desc(), Batch.slot_index.desc())
        )
    )
    vids = {UUID(v) for row in rows for v in row.summary_json.get("proxy_ids", [])}
    ready = {
        str(v)
        for v in db.scalars(
            select(AssetVersion.id)
            .join(Asset)
            .where(
                Asset.project_id == pid,
                AssetVersion.id.in_(vids),
                AssetVersion.proxy_720.is_not(None),
            )
        )
    }
    missing = [v for v in vids if str(v) not in ready]
    failed = set()
    if missing:
        events = (
            select(
                AuditEvent.target_id,
                AuditEvent.action,
                func.row_number()
                .over(partition_by=AuditEvent.target_id, order_by=AuditEvent.created_at.desc())
                .label("pos"),
            )
            .where(
                AuditEvent.project_id == pid,
                AuditEvent.target_id.in_(missing),
                AuditEvent.action.in_(
                    (media_proxy.FAILED, media_proxy.QUEUED, media_proxy.STARTED, media_proxy.READY)
                ),
            )
            .subquery()
        )
        failed = {
            str(i)
            for i in db.scalars(
                select(events.c.target_id).where(
                    events.c.pos == 1, events.c.action == media_proxy.FAILED
                )
            )
        }
    history = [batch_view(r, ready, failed) for r in rows]
    by_batch = {v.id: v for v in history}
    waiting, errors = [], []
    live = TrackAMix.status.in_(
        ["queued", "running", "waiting_review"]
    ) & TrackAMix.review_decision.is_(None)
    query = _mixes(pid).where(live | TrackAMix.daily_batch_id.in_(by_batch.keys()))
    for row in db.execute(query.order_by(TrackAMix.created_at.desc(), TrackAMix.id)):
        view = by_batch.get(row.batch_id)
        if view:
            view.mix_rendered += int(row.status == "waiting_review")
            view.mix_queued += int(row.status in ("queued", "running"))
            view.mix_waiting_review += int(
                row.status == "waiting_review" and not row.review_decision
            )
            view.mix_failed += int(row.status == "failed")
        if row.status == "failed":
            errors.append(_mix_view(row))
        elif not row.review_decision:
            waiting.append(_mix_view(row))
    return DailyBrief(
        pending_mixes=waiting,
        failed_mixes=errors,
        date_local=day,
        config=rules(pack),
        latest=history[0] if history and history[0].batch_date == day else None,
        history=history,
        pending=list(pending(db, pid)),
        remaining_daily_cents=daily_budget.remaining(db, pid, pack),
        available_cents=projects.summarize(db, pid).available_cents,
        new_item_ids=[
            i for r in rows if r.batch_date == day for i in r.summary_json.get("new_item_ids", [])
        ],
    )


@router.put("/config")
def configure(data: DailyAutomationConfig, db: DB, member: Access) -> DailyAutomationConfig:
    require_editor(member)
    project = engine._lock(db, member.project_id)
    ext = {**project.pack_config.get("extensions", {}), "daily_automation": data.model_dump()}
    try:
        project.pack_config = projects.checked_pack({**project.pack_config, "extensions": ext})
    except ValueError as exc:
        raise HTTPException(422, "项目配置超过大小限制。") from exc
    log_event(
        db,
        member,
        "daily.configured",
        project.id,
        enabled=data.enabled,
        auto_track_a_mix=data.auto_track_a_mix,
        daily_mix_quota=data.daily_mix_quota,
        cap=data.daily_budget_cap_cents,
    )
    return data


class DailyTrigger(Command):
    allow_extra_slot: StrictBool = False


@router.post("/run", status_code=202)
def trigger(
    data: DailyTrigger, db: DB, member: Access, background: BackgroundTasks
) -> DailyBatchView:
    require_editor(member)
    row, created = engine.claim(
        db, member, engine.today(), request_id=data.request_id, extra=data.allow_extra_slot
    )
    if created:
        background.add_task(engine.send_batch, row.id)
    return batch_view(row)


class DailyChoice(Input):
    run_id: UUID
    step_id: UUID
    gate: Literal["G1", "BUDGET"] = "G1"
    decision: Literal["approve", "skip"] = "approve"
    authorization: Authorization | None = None


class DailyApproval(Command):
    items: list[DailyChoice] = Field(min_length=1, max_length=20)


class DailyOutcome(BaseModel):
    run_id: UUID
    success: bool
    reason: str | None = None


def approve_one(svc, item, key, projected):
    db, member = svc.db, svc.member
    run = db.scalar(
        select(OrchestratorRun)
        .filter_by(id=item.run_id, project_id=member.project_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if not run or not run.context_json.get("daily_batch_id"):
        raise HTTPException(404, "未找到本项目每日备料任务。")
    ctx = run.context_json
    wait = ctx.get("waiting")
    if not wait or run.current_gate != item.gate or str(item.step_id) != wait["step_id"]:
        raise HTTPException(409, "门禁已变更。请刷新。")
    skip = item.decision == "skip"
    charge = 0
    if item.gate == "G1":
        if wait["step"] != "trend_validation" or item.authorization:
            raise HTTPException(409, "仅可集中确认趋势预评估。")
        if not skip:
            charge = estimate(ctx)
            daily_budget.guard(db, member, run, charge, projected=projected)
    elif skip or not item.authorization or not wait.get("quote"):
        raise HTTPException(409, "BUDGET 必须逐条明确授权外发与预留。")
    cmd = GateResolution(
        request_id=key,
        gate=item.gate,
        decision="approve",
        step_id=item.step_id,
        skip=skip,
        authorization=item.authorization,
        note="每日自动化 · 人工确认",
    )
    orchestrator.apply(svc, "resolve", cmd, run.id)
    return charge


@router.post("/batch-approve")
def batch_approve(data: DailyApproval, svc: RuntimeServices) -> list[DailyOutcome]:
    db, member = svc.db, svc.member
    require_editor(member)
    pid = member.project_id
    engine._lock(db, pid)
    digest = sha256(data.model_dump_json().encode()).hexdigest()
    prev = db.scalar(
        select(AuditEvent).filter_by(
            target_id=pid, action="daily.approved", request_key=data.request_id
        )
    )
    if prev:
        if prev.actor_id != member.user_id or prev.details["digest"] != digest:
            raise HTTPException(409, "相同请求编号不可更换审批人或审批内容。")
        return [DailyOutcome.model_validate(r) for r in prev.details["results"]]
    results = []
    projected = 0
    for idx, item in enumerate(data.items):
        checkpoint = len(svc.background.tasks)
        try:
            with db.begin_nested():
                amount = approve_one(svc, item, f"daily-gate:{digest}:{idx}", projected)
            projected += amount
            results.append(DailyOutcome(run_id=item.run_id, success=True))
        except (HTTPException, IntegrityError) as exc:
            del svc.background.tasks[checkpoint:]
            reason = exc.detail if isinstance(exc, HTTPException) else "任务冲突。请刷新后重试。"
            results.append(DailyOutcome(run_id=item.run_id, success=False, reason=str(reason)))
    log_event(
        db,
        member,
        "daily.approved",
        pid,
        request_key=data.request_id,
        digest=digest,
        results=[o.model_dump(mode="json") for o in results],
    )
    return results
