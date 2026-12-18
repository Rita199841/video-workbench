"""Daily reservations are a conservative gross ceiling, separate from the project ledger."""

from datetime import UTC, datetime, time, timedelta

from fastapi import HTTPException
from sqlalchemy import select

from app import projects
from app.auth import log_event
from app.daily_config import rules
from app.integrations.viral_pool import SHANGHAI
from app.models import AuditEvent, CostEntry, Project, now

ACTION = "daily.budget_authorized"


def remaining(db, pid, pack):
    start = datetime.combine(now().astimezone(SHANGHAI).date(), time.min, SHANGHAI)
    events = db.execute(
        select(AuditEvent.target_id, AuditEvent.details)
        .filter_by(project_id=pid, action=ACTION)
        .where(
            AuditEvent.created_at >= start.astimezone(UTC),
            AuditEvent.created_at < (start + timedelta(days=1)).astimezone(UTC),
        )
    )
    amounts = {step: details["cents"] for step, details in events}
    # A late receipt above its quote must reduce the next authorization too.
    if amounts:
        for table in projects.PAID_RUN_REGISTRY.values():
            charges = (
                select(table.request_key, CostEntry.amount_cents)
                .join(CostEntry, table.charge_id == CostEntry.id)
                .where(
                    table.project_id == pid,
                    CostEntry.project_id == pid,
                    table.request_key.in_(amounts),
                    CostEntry.amount_cents.is_not(None),
                )
            )
            for key, cents in db.execute(charges):
                amounts[key] = max(amounts[key], cents)
    return max(0, rules(pack).daily_budget_cap_cents - sum(amounts.values()))


def guard(db, member, run, cents, *, step=None, projected=0):
    """Also called by the single-run GATE route, inside the paid reservation transaction."""
    pid = member.project_id
    projects.budget_row(db, pid)
    pack = db.scalar(select(Project.pack_config).filter_by(id=pid))
    if cents + projected > remaining(db, pid, pack):
        raise HTTPException(409, "超过本项目每日自动化预算上限。")
    if cents + projected > projects.summarize(db, pid).available_cents:
        raise HTTPException(409, "项目可用预算不足。")
    if step is not None:
        log_event(
            db, member, ACTION, step.id, request_key=str(step.id), cents=cents, run_id=str(run.id)
        )
