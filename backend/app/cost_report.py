"""Read-only reporting on the existing ledger and independent delivery chains."""

from datetime import UTC, date, datetime, time, timedelta, timezone

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel
from sqlalchemy import case, func, select

from app.auth import DB, Access
from app.harness.context_builder import ProjectContext, build_project_context
from app.integrations.analytics import UnitEconomicsSummary, compute_unit_economics
from app.models import CostEntry, RenderReview, RenderRun, TrackAMix
from app.projects import PAID_RUN_REGISTRY

router = APIRouter(prefix="/projects/{project_id}")
REPORT_ZONE = timezone(timedelta(hours=8))


class Charges(BaseModel):
    confirmed_cents: int = 0
    estimated_cents: int = 0
    pending_count: int = 0
    refund_offset_cents: int = 0


class CostReportView(UnitEconomicsSummary):
    from_date: date | None
    to_date: date | None
    by_kind: dict[str, Charges]
    track_a: int
    track_b: int
    confirmed_cents: int
    estimated_cents: int
    pending_count: int


@router.get("/overview", tags=["projects"])
def overview(db: DB, member: Access) -> ProjectContext:
    ctx = build_project_context(db, member.project_id)
    snapshot = ctx.model_dump(mode="json")
    for key in ("draft_saved", "confirmed_sent"):
        snapshot["publishing"]["attempts"].setdefault(key, 0)
    return ProjectContext.model_validate(snapshot)


@router.get("/cost-report", tags=["costs"])
def cost_report(
    db: DB, member: Access, from_date: date | None = None, to_date: date | None = None
) -> CostReportView:
    """Inclusive UTC+08 business dates. Count each delivery on its first approval."""
    if from_date and to_date and from_date > to_date:
        raise HTTPException(422, "开始日期不能晚于结束日期。")
    pid = member.project_id

    def window(field):
        if from_date and from_date != date.min:
            yield field >= datetime.combine(from_date, time.min, REPORT_ZONE).astimezone(UTC)
        if to_date and to_date != date.max:
            yield field < datetime.combine(
                to_date + timedelta(days=1), time.min, REPORT_ZONE
            ).astimezone(UTC)

    amount = CostEntry.amount_cents
    kind = func.coalesce(CostEntry.run_kind, "manual")
    # Current schema disallows negative entries. Never treat a corrected estimate
    # as a refund. Signed offsets, when present, are deducted exactly once.
    rows = db.execute(
        select(
            kind,
            func.sum(case(((amount >= 0) & ~CostEntry.estimated, amount), else_=0)),
            func.sum(case(((amount >= 0) & CostEntry.estimated, amount), else_=0)),
            func.count().filter(amount.is_(None)),
            func.sum(case((amount < 0, -amount), else_=0)),
        )
        .where(CostEntry.project_id == pid, *window(CostEntry.created_at))
        .group_by(kind)
    )
    groups = {k: Charges() for k in (*PAID_RUN_REGISTRY, "manual")}
    for k, actual, estimated, pending, offset in rows:
        groups[k] = Charges(
            confirmed_cents=actual,
            estimated_cents=estimated,
            pending_count=pending,
            refund_offset_cents=offset,
        )

    def approvals(model, identity, review_fk):
        decisions = (
            select(review_fk.label("version"), func.min(RenderReview.created_at).label("at"))
            .join(model, model.id == review_fk)
            .where(model.project_id == pid, RenderReview.action == "approved")
            .group_by(review_fk)
            .subquery()
        )
        # Older imports may only carry a decision on the delivery itself.
        first = func.min(func.coalesce(decisions.c.at, model.finished_at, model.created_at))
        deliveries = (
            select(identity)
            .outerjoin(decisions, decisions.c.version == model.id)
            .where(model.project_id == pid, model.review_decision == "approved")
            .group_by(identity)
            .having(*window(first))
            .subquery()
        )
        return db.scalar(select(func.count()).select_from(deliveries))

    a = approvals(TrackAMix, TrackAMix.run_id, RenderReview.mix_id)
    b = approvals(RenderRun, RenderRun.root_delivery_task_id, RenderReview.render_id)
    confirmed = sum(x.confirmed_cents for x in groups.values())
    estimate = sum(x.estimated_cents for x in groups.values())
    unit = compute_unit_economics(
        total_cost_cents=confirmed + estimate,
        accepted_deliveries=a + b,
        refund_offset_cents=sum(x.refund_offset_cents for x in groups.values()),
        currency="CNY",
    )
    return CostReportView(
        **unit.model_dump(),
        from_date=from_date,
        to_date=to_date,
        track_a=a,
        track_b=b,
        by_kind=groups,
        confirmed_cents=confirmed,
        estimated_cents=estimate,
        pending_count=sum(x.pending_count for x in groups.values()),
    )
