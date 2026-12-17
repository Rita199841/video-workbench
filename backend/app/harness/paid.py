"""Shared single-attempt execution and settlement boundary for paid creative jobs."""

import re
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from decimal import ROUND_CEILING, Decimal
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import projects
from app.auth import log_event
from app.core.config import get_settings
from app.integrations.video_analysis import CreativeAIError, ModelSettings
from app.models import (
    CostEntry,
    Member,
    PaidAttempt,
    Reservation,
    User,
    now,
)

QUEUE_TTL = timedelta(minutes=15)
RUN_TTL = timedelta(minutes=5)


def _utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def lock_editor(db: Session, pid: UUID, uid: UUID) -> None:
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


def ensure_idle(db: Session, pid: UUID, table: type[PaidAttempt]) -> None:
    # The caller holds the shared budget lock. Only serialize work in this lane.
    projects.paid_kind(table)
    if db.scalar(
        select(table.id)
        .where(table.project_id == pid, table.status.in_(("queued", "running")))
        .limit(1)
    ):
        raise HTTPException(409, "该类任务已在排队或运行中。")


def check_quote(config: ModelSettings | None, provider: str, model: str, cents: int) -> None:
    if not config or not config.configured:
        raise HTTPException(503, "服务端未配置模型或单次预留金额。")
    if (config.provider, config.name, config.reserve_cents) != (provider, model, cents):
        raise HTTPException(409, "模型或预留金额已变更。请重新确认本次授权。")


def _locked[T: PaidAttempt](db: Session, table: type[T], run_id: UUID, status: str) -> T | None:
    projects.paid_kind(table)
    pid = db.scalar(select(table.project_id).where(table.id == run_id))
    if not pid:
        return None
    projects.budget_row(db, pid)
    return db.scalar(
        select(table)
        .where(table.id == run_id, table.status == status)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _actor(run: PaidAttempt) -> Member:
    # Used for attribution only. Current permission is checked before dispatch.
    return Member(project_id=run.project_id, user_id=run.actor_id)


def _kind(run: PaidAttempt) -> str:
    return projects.paid_kind(type(run))


def _not_sent(db: Session, run: PaidAttempt, reason: str) -> None:
    db.get_one(Reservation, run.reservation_id).released = True
    run.status, run.error = "failed", reason
    log_event(db, _actor(run), _kind(run) + ".not_sent", run.id, reason=reason)


def cancel_queued(db: Session, member: Member, kind: str, ident: UUID, key: UUID) -> bool:
    """Share the worker claim lock. Only release an owned, provably unsent request."""
    run = _locked(db, projects.paid_table(kind), ident, "queued")
    if run is None:
        return False
    if run.project_id != member.project_id or run.request_key != key:
        raise HTTPException(409, "授权记录与编排步骤不匹配。")
    lock_editor(db, member.project_id, member.user_id)
    _not_sent(db, run, "编排已取消。未向外部服务发送。")
    return True


def _settlement(usage: dict, reserve_cents: int) -> tuple[int | None, bool, str]:
    """Only trusted adapter receipts enter here. Never equate tokens or USD with CNY."""
    if usage.get("needs_reconciliation") is True:
        return None, False, "missing_receipt"
    for key in ("amount_cents", "estimated_cents"):
        value = usage.get(key)
        if value is not None:
            if type(value) is not int or not 0 <= value <= 10**12:
                return None, False, "invalid_receipt"
            return value, key == "estimated_cents", key
    amount = usage.get("amount_usd")
    metered = any(
        type(value) is int and 0 < value < 2**63
        for value in (
            usage.get("total_tokens"),
            usage.get("input_tokens"),
            usage.get("output_tokens"),
        )
    )
    if amount is not None:
        if not isinstance(amount, str) or not re.fullmatch(
            r"[0-9]{1,16}(?:\.[0-9]{1,20})?", amount
        ):
            return None, False, "invalid_receipt"
        usd = Decimal(amount)
        if not usd:
            return 0, False, "zero_usd"
        rate = get_settings().creative_usd_cny_rate
        if re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,8})?", rate) and Decimal(rate) > 0:
            cents = int((usd * Decimal(rate) * 100).to_integral_value(rounding=ROUND_CEILING))
            if cents > 10**12:
                return None, False, "invalid_receipt"
            return cents, True, f"usd_cny@{rate}"
        if usage.get("currency") == "USD":
            return None, False, "missing_receipt"
        metered = True
    if metered:
        # The quote explicitly authorizes this per-call estimate when no CNY price is available.
        return reserve_cents, True, "authorized_estimate"
    return None, False, "missing_receipt"


def _record(db: Session, run: PaidAttempt, usage: dict | None, error: str | None) -> None:
    kind = _kind(run)
    if not isinstance(usage, dict):
        usage = {}
    amount, estimated, basis = _settlement(usage, run.reserve_cents)
    run.usage = {**usage, "settlement_basis": basis, "result_saved": error is None}
    tokens = usage.get("total_tokens")
    evidence = {
        "amount_cents": "人民币实付回执",
        "estimated_cents": "服务方预估金额",
        "zero_usd": "零费用回执",
        "authorized_estimate": "按授权单次预留金额估算",
        "invalid_receipt": "费用回执无效",
        "missing_receipt": "缺少费用回执",
    }.get(basis, f"美元折算预估 · 汇率 {basis.removeprefix('usd_cny@')}")
    if tokens is not None:
        evidence += f" · tokens {tokens}"
    if usage.get("amount_usd") is not None:
        evidence += f" · USD {usage['amount_usd']}"
    charge = CostEntry(
        project_id=run.project_id,
        actor_id=run.actor_id,
        event_key=f"{kind}:{run.id}",
        run_kind=kind,
        tool=run.model,
        evidence=evidence[:128],
        amount_cents=amount,
        reported_cents=amount,
        estimated=estimated,
    )
    db.add(charge)
    db.flush()
    run.charge_id = charge.id
    run.error = error
    if amount is None:
        run.status = "needs_reconciliation"
        run.error = error or "结果已保存。费用回执缺失或无效。请核实后继续。"
    else:
        run.status = "waiting_review" if error is None else "failed"
        db.get_one(Reservation, run.reservation_id).released = True
        log_event(
            db,
            _actor(run),
            "budget.released",
            run.reservation_id,
            charge_id=str(charge.id),
            amount_cents=amount,
            estimated=estimated,
        )
    log_event(
        db,
        _actor(run),
        "charge.recorded",
        charge.id,
        run_id=str(run.id),
        basis=basis,
        amount_cents=amount,
        estimated=estimated,
    )
    log_event(db, _actor(run), kind + "." + run.status, run.id, charge_id=str(charge.id))


def _check_budget(db: Session, run: PaidAttempt) -> None:
    reservation = db.get_one(Reservation, run.reservation_id)
    balance = projects.read_summary(db, _actor(run))
    if (
        reservation.released
        or reservation.project_id != run.project_id
        or reservation.amount_cents != run.reserve_cents
        or balance.pending_by_kind.get(_kind(run))
        or balance.limit_cents < balance.committed_cents
    ):
        raise HTTPException(409, "项目预算已变动。")


def execute[T: PaidAttempt, R](
    db: Session,
    table: type[T],
    run_id: UUID,
    prepare: Callable[[T], tuple[Callable[[], tuple[dict, dict]], Callable[[dict], R]]],
    save: Callable[[T, R], None],
) -> None:
    """Only pass detached input data to the external call, never a live transaction."""
    run = _locked(db, table, run_id, "queued")
    if not run:
        return
    try:
        if _utc(run.created_at) + QUEUE_TTL <= now():
            raise HTTPException(409, "排队授权已过期。")
        member = db.get(Member, (run.project_id, run.actor_id))
        user = db.get(User, run.actor_id)
        if not member or not user or not user.active or member.role not in ("admin", "editor"):
            raise HTTPException(403, "发起人的项目权限已撤销。")
        _check_budget(db, run)
        send, validate = prepare(run)
        lock_editor(db, run.project_id, run.actor_id)
        if _utc(run.created_at) + QUEUE_TTL <= now():
            raise HTTPException(409, "排队授权已过期。")
    except HTTPException as exc:
        _not_sent(db, run, f"未外发 · {exc.detail}")
        db.commit()
        return

    run.status, run.started_at = "running", now()
    log_event(db, _actor(run), _kind(run) + ".started", run_id)
    db.commit()
    error, usage, sent = None, {}, True
    try:
        raw, usage = send()
        result = validate(raw)
    except CreativeAIError as exc:
        sent, usage, error = exc.submitted, exc.usage, str(exc)
    except ValueError:
        error = "模型结果未通过字段或时间校验。"
    except Exception:
        error = "外部请求状态未知。需核实费用。"
    run = _locked(db, table, run_id, "running")
    if not run:
        return
    if not sent:
        _not_sent(db, run, error or "请求未发出。")
    else:
        if error is None:
            save(run, result)
        _record(db, run, usage, error)
    db.commit()


def recover(db: Session, table: type[PaidAttempt], current: datetime) -> list[UUID]:
    """Redispatch only unclaimed rows. Lost attempts need a billing check."""
    candidates = db.execute(
        select(table.id, table.status)
        .where(
            ((table.status == "queued") & (table.created_at < current - timedelta(minutes=1)))
            | ((table.status == "running") & (table.started_at < current - RUN_TTL))
        )
        .order_by(table.project_id)
    ).all()
    unclaimed = []
    for rid, status in candidates:
        run = _locked(db, table, rid, status)
        if not run:
            continue
        if status == "running":
            _record(db, run, {}, "执行超时。外发结果未知。请先核实费用。")
        elif _utc(run.created_at) + QUEUE_TTL <= current:
            _not_sent(db, run, "排队授权已过期。未外发。")
        else:
            unclaimed.append(rid)
    db.commit()
    return unclaimed
