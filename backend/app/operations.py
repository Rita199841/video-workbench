"""Manual scheduling and independent controls over the existing daily engine."""

from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid5

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import AwareDatetime, BaseModel, Field, StrictBool, ValidationError
from sqlalchemy import select

from app import daily_automation as daily
from app import publish_schema as schema
from app import publishing
from app.auth import DB, Access, Account, membership, require_editor
from app.daily_config import rules
from app.harness import daily_automation as engine
from app.integrations.draftpilot.devices import KEY, devices
from app.models import AuditEvent, Project, now
from app.models import DailyAutomationBatch as Batch
from app.research import StrictInput

router = APIRouter()


class Pair(StrictInput):
    output_version_id: UUID
    candidate_id: UUID
    scheduled_at: AwareDatetime
    product_url: str


class Schedule(schema.Command):
    project_id: UUID
    device_key: str = Field(pattern=KEY)
    items: list[Pair] | None = Field(default=None, min_length=1, max_length=30)
    output_version_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=30)
    candidate_ids: list[UUID] | None = Field(default=None, min_length=1, max_length=30)
    scheduled_at: AwareDatetime | None = None
    interval_minutes: int = Field(default=30, ge=1, le=1440, strict=True)
    product_url: str | None = None

    def pairs(self):
        if self.items and not self.model_fields_set.intersection(
            {
                "output_version_ids",
                "candidate_ids",
                "scheduled_at",
                "interval_minutes",
                "product_url",
            }
        ):
            return self.items
        if (
            not self.items
            and self.output_version_ids
            and self.candidate_ids
            and len(self.output_version_ids) == len(self.candidate_ids)
            and self.product_url
            and self.scheduled_at
        ):
            return [
                Pair(
                    output_version_id=v,
                    candidate_id=c,
                    product_url=self.product_url,
                    scheduled_at=self.scheduled_at + timedelta(minutes=self.interval_minutes * i),
                )
                for i, (v, c) in enumerate(
                    zip(self.output_version_ids, self.candidate_ids, strict=True)
                )
            ]
        raise HTTPException(422, "请逐条配对或提供等长的成片和标题列表及起始排期。")


@router.post("/publish/plans/batch", tags=["publishing"])
def schedule(data: Schedule, db: DB, account: Account) -> list[schema.Plan]:
    member = membership(data.project_id, db, account)
    project, prior, record = publishing._command(db, member, data, "batch")
    if prior:
        event = db.scalars(
            select(AuditEvent).filter_by(
                project_id=project.id,
                target_id=project.id,
                action=publishing.ACTION,
                request_key=str(data.request_id),
            )
        ).one()
        return [
            publishing._view(project, publishing._plan(db, project.id, UUID(i)))
            for i in event.details["ids"]
        ]
    try:
        device = devices().get(data.device_key)
    except ValueError:
        raise HTTPException(503, "请核实设备配置。") from None
    if not device or not device.account_handle:
        raise HTTPException(422, "请先为手机渠道配置发布账号。")
    plans = []
    last = None
    try:
        for i, pair in enumerate(data.pairs()):
            if last and pair.scheduled_at <= last:
                raise HTTPException(422, "同一手机的排期必须按时间递增。")
            last = pair.scheduled_at
            row, _ = publishing._current(db, project, pair.candidate_id)
            if row.output_version_id != pair.output_version_id:
                raise HTTPException(409, "标题与已选成片版本不一致。")
            command = schema.Save(
                request_id=uuid5(data.request_id, str(i)),
                account=device.account_handle,
                candidate_id=row.id,
                title=row.title,
                hashtags=row.hashtags,
                product_url=pair.product_url,
                scheduled_at=last.isoformat(),
            )
            plans.append(publishing.save_plan(db, member, command, device))
    except (ValidationError, OverflowError):
        raise HTTPException(422, "请核对选定标题、标签、链接和排期。") from None
    record(plans[0].id, ids=[str(p.id) for p in plans], device_key=device.key)
    return plans


Task = Literal["collection", "track_a_mix"]


class Switch(StrictInput):
    enabled: StrictBool


class Automation(BaseModel):
    task: Task
    enabled: bool
    run_time_local: str
    timezone: str = "Asia/Shanghai"
    frequency: str = "daily"
    config: dict
    last_run: daily.DailyBatchView | None
    next_run_at: datetime | None


def summary(db, pid, task):
    cfg = rules(db.get_one(Project, pid).pack_config)
    mix = task == "track_a_mix"
    enabled = cfg.auto_track_a_mix if mix else cfg.enabled
    current = now().astimezone(engine.SHANGHAI)
    hour, minute = map(int, cfg.run_time_local.split(":"))
    planned = current.replace(hour=hour, minute=minute, second=0, microsecond=0)
    last = None
    consumed = False
    for row in db.scalars(
        select(Batch).filter_by(project_id=pid).order_by(Batch.created_at.desc())
    ):
        if row.slot_index == 1 and row.batch_date == current.date():
            consumed = True
        info = row.summary_json
        kinds = info.get("tasks") or (
            [info["task"]]
            if info.get("task")
            else ["collection"]
            + (["track_a_mix"] if info.get("mix_queued") or info.get("mix_skipped_reason") else [])
        )
        if task in kinds and last is None:
            last = daily.batch_view(row)
            last.mix_queued = info.get("mix_queued", 0)
        if last and (consumed or row.batch_date < current.date()):
            break
    if consumed:
        planned += timedelta(days=1)
    elif planned < current:
        planned = current.replace(second=0, microsecond=0) + timedelta(minutes=1)
    return Automation(
        task=task,
        enabled=enabled,
        run_time_local=cfg.run_time_local,
        config=cfg.model_dump(),
        last_run=last,
        next_run_at=planned if enabled and (not mix or cfg.daily_mix_quota) else None,
    )


@router.get("/automations", tags=["automation"])
def automations(db: DB, member: Access) -> list[Automation]:
    return [summary(db, member.project_id, t) for t in ("collection", "track_a_mix")]


@router.put("/automations/{task}", tags=["automation"])
def toggle(task: Task, data: Switch, db: DB, member: Access) -> Automation:
    require_editor(member)
    cfg = rules(engine._lock(db, member.project_id).pack_config)
    key = "enabled" if task == "collection" else "auto_track_a_mix"
    daily.configure(cfg.model_copy(update={key: data.enabled}), db, member)
    return summary(db, member.project_id, task)


@router.post("/automations/{task}/run", status_code=202, tags=["automation"])
def run(
    task: Task, data: schema.Command, db: DB, member: Access, background: BackgroundTasks
) -> daily.DailyBatchView:
    require_editor(member)
    row, created = engine.claim(
        db, member, engine.today(), request_id=str(data.request_id), extra=True, task=task
    )
    if created:
        background.add_task(engine.send_batch, row.id)
    return daily.batch_view(row)
