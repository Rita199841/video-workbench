"""Project-scoped orchestration commands and backwards-compatible read views."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict
from sqlalchemy import select

from app import assets
from app.auth import DB, Access, Account
from app.harness.orchestration_inputs import Command, Create, GateResolution
from app.harness.orchestration_services import Services
from app.harness.orchestrator import apply
from app.models import OrchestratorRun, OrchestratorStep

router = APIRouter(prefix="/projects/{project_id}/orchestrator/runs", tags=["orchestrator"])


class Record(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    status: str
    created_at: datetime
    updated_at: datetime


class StepView(Record):
    run_id: UUID
    step_key: str
    executor_type: Literal["skill", "api"]
    executor_name: str
    input_ref: str | None
    output_ref: str | None
    cost_cents: int | None
    error_message: str | None


class RunView(Record):
    project_id: UUID
    goal: str
    current_gate: str | None
    created_by: UUID


class RunDetail(RunView):
    pack_snapshot: dict
    context_json: dict
    steps: list[StepView]


@router.get("")
def runs(
    db: DB,
    member: Access,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[RunView]:
    rows = db.scalars(
        select(OrchestratorRun)
        .where(OrchestratorRun.project_id == member.project_id)
        .order_by(OrchestratorRun.created_at.desc(), OrchestratorRun.id)
        .limit(limit)
        .offset(offset)
    )
    return [RunView.model_validate(row) for row in rows]


@router.get("/{run_id}")
def detail(run_id: UUID, db: DB, member: Access) -> RunDetail:
    run = db.scalar(select(OrchestratorRun).filter_by(project_id=member.project_id, id=run_id))
    if not run:
        raise HTTPException(404, "找不到此项目的编排记录。")
    steps = list(
        db.scalars(
            select(OrchestratorStep)
            .filter_by(run_id=run.id)
            .order_by(OrchestratorStep.created_at, OrchestratorStep.id)
        )
    )
    if run.request_key:
        order = {spec["key"]: i for i, spec in enumerate(run.context_json["plan"])}
        steps.sort(key=lambda step: order[step.step_key])
    return RunDetail(
        **RunView.model_validate(run).model_dump(),
        pack_snapshot=run.pack_snapshot,
        context_json=run.context_json,
        steps=[StepView.model_validate(step) for step in steps],
    )


def _services(
    db: DB, member: Access, account: Account, store: assets.Store, background: BackgroundTasks
) -> Services:
    return Services(db, member, account, store, background)


RuntimeServices = Annotated[Services, Depends(_services)]


def _write(svc: Services, op: str, data: Command, run_id: UUID | None = None) -> RunDetail:
    rid = apply(svc, op, data, run_id)
    return detail(rid, svc.db, svc.member)


@router.post("", status_code=201)
def create(data: Create, svc: RuntimeServices) -> RunDetail:
    return _write(svc, "create", data)


@router.post("/{run_id}/advance")
def advance(run_id: UUID, data: Command, svc: RuntimeServices) -> RunDetail:
    return _write(svc, "advance", data, run_id)


@router.post("/{run_id}/gates/resolve")
def resolve(run_id: UUID, data: GateResolution, svc: RuntimeServices) -> RunDetail:
    return _write(svc, "resolve", data, run_id)


@router.post("/{run_id}/cancel")
def cancel(run_id: UUID, data: Command, svc: RuntimeServices) -> RunDetail:
    return _write(svc, "cancel", data, run_id)
