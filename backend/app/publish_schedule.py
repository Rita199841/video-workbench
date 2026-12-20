"""Beijing calendar, manual dispatch and second-stage receipts."""

from collections import Counter, defaultdict
from datetime import date, datetime, timedelta
from urllib.parse import urlsplit
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select

from app import publish_schema as schema
from app import publishing as center
from app.assets import Store
from app.auth import DB, Access, log_event, require_editor
from app.daily_config import rules
from app.harness import draftpilot
from app.integrations.draftpilot import AScriptDraftPilotClient, devices
from app.integrations.draftpilot.client import CHUNK, MAX_IMAGE, image_type
from app.integrations.draftpilot.devices import KEY
from app.integrations.viral_pool import SHANGHAI
from app.media_response import PRIVATE
from app.models import (
    DraftPilotJob,
    Project,
    PublishAttempt,
    PublishBatch,
    PublishPlan,
    PublishReceipt,
    now,
)

router = APIRouter(prefix="/projects/{project_id}/publishing", tags=["publishing"])


class DeviceSlot(BaseModel):
    account_handle: str | None = None
    channel_name: str | None = None
    platform: str | None = None
    key: str
    label: str
    project: str
    online: bool | None = None


def _slots():
    try:
        return devices(readonly=True)
    except ValueError:
        raise HTTPException(503, "请管理员检查手机槽位配置。") from None


@router.get("/devices", response_model_exclude_unset=True)
def slots(member: Access, response: Response, probe: bool = False) -> list[DeviceSlot]:
    response.headers.update(PRIVATE)
    return [
        DeviceSlot(
            **s.model_dump(exclude_none=True),
            online=AScriptDraftPilotClient(s).probe() if probe else None,
        )
        for s in _slots().values()
    ]


class ScheduleDay(BaseModel):
    date_local: date
    count: int
    quota: int
    gap: int


class ScheduleEntry(BaseModel):
    plan: schema.Plan
    date_local: date
    attempt: schema.Item | None
    conflicts: list[UUID]


class ScheduleBoard(BaseModel):
    dates: list[date]
    accounts: list[str]
    days: list[ScheduleDay]
    entries: list[ScheduleEntry]
    unscheduled: list[schema.Source]


@router.get("/schedule")
def schedule(
    db: DB,
    member: Access,
    response: Response,
    start: date | None = None,
    days: int = Query(7, ge=1, le=14),
) -> ScheduleBoard:
    response.headers.update(PRIVATE)
    start = start or now().astimezone(SHANGHAI).date()
    try:
        dates = [start + timedelta(days=i) for i in range(days)]
    except OverflowError:
        raise HTTPException(422, "日期超出支持范围。") from None
    project = db.get_one(Project, member.project_id)
    quota = rules(project.pack_config).daily_video_quota
    latest = {}
    for batch in center._batches(db, project.id):
        for item in batch.items:
            latest.setdefault(item.plan_id, item)
    accounts = {}
    booked = set()
    per_account = defaultdict(list)
    for plan in db.scalars(
        select(PublishPlan)
        .filter_by(project_id=project.id, superseded_at=None)
        .order_by(PublishPlan.created_at.desc())
    ):
        when = datetime.fromisoformat(plan.snapshot["scheduled_at"]).astimezone(SHANGHAI)
        accounts.setdefault(plan.account_key, plan.snapshot["account"])
        booked.add(plan.output_version_id)
        per_account[plan.account_key].append((when, plan))
    entries = []
    for plans in per_account.values():
        plans.sort(key=lambda pair: pair[0])
        for i, (when, plan) in enumerate(plans):
            if when.date() not in dates:
                continue
            # Include neighbors across midnight, even beyond the visible range.
            conflicts = []
            for step in (-1, 1):
                j = i + step
                while 0 <= j < len(plans) and abs(plans[j][0] - when) < timedelta(hours=2):
                    conflicts.append(plans[j][1].id)
                    j += step
            entries.append(
                ScheduleEntry(
                    plan=center._view(project, plan),
                    date_local=when.date(),
                    attempt=latest.get(plan.id),
                    conflicts=conflicts,
                )
            )
    counts = Counter(e.date_local for e in entries)
    pool = [
        s
        for s in center._sources(db, project).values()
        if s.output_version_id not in booked and not s.blockers
    ]
    return ScheduleBoard(
        dates=dates,
        accounts=[accounts[k] for k in sorted(accounts)],
        entries=entries,
        unscheduled=pool,
        days=[
            ScheduleDay(date_local=d, count=counts[d], quota=quota, gap=max(0, quota - counts[d]))
            for d in dates
        ],
    )


class DraftPush(schema.Export):
    device_key: str = Field(pattern=KEY)


@router.post("/draftpilot/push", status_code=202)
def push(data: DraftPush, db: DB, member: Access, background: BackgroundTasks) -> schema.Batch:
    project, prior, record = center._command(db, member, data, "draftpilot.push")
    if prior:
        return center._batches(db, project.id, prior)[0]
    device = _slots().get(data.device_key)
    if not device:
        raise HTTPException(422, "设备槽位未配置。")
    for pid in data.plan_ids:
        plan = center._plan(db, project.id, pid)
        center._verify(project, plan, approved=True)
        if not device.matches(plan):
            raise HTTPException(409, "渠道账号或设备已变更。请核实并重新排期。")
        if not plan.confirmed_by or not all(
            (plan.checks or {}).get(k) is True
            for k in ("video", "account", "copy", "tags", "product", "schedule")
        ):
            raise HTTPException(409, "缺少完整 G3 确认。")
    if db.scalar(
        select(PublishAttempt.id)
        .where(
            PublishAttempt.plan_id.in_(data.plan_ids),
            PublishAttempt.status.not_in(("failed", "retry_allowed")),
        )
        .limit(1)
    ):
        raise HTTPException(409, "已有交接或待核实记录。不能重复推送。")
    if db.scalar(
        select(PublishAttempt.id)
        .filter_by(device_key=data.device_key, status="needs_review")
        .limit(1)
    ):
        raise HTTPException(409, "该设备存在结果未知的推送。请先人工核实。")
    batch = PublishBatch(project_id=project.id, actor_id=member.user_id)
    db.add(batch)
    db.flush()
    for n, pid in enumerate(data.plan_ids, 1):
        attempt = PublishAttempt(
            batch_id=batch.id,
            plan_id=pid,
            row=n,
            status="push_queued",
            delivery_channel="draftpilot",
            device_key=data.device_key,
        )
        db.add(attempt)
        db.flush()
        db.add(
            DraftPilotJob(
                project_id=project.id,
                attempt_id=attempt.id,
                job_id=uuid4().hex,
                device_key=data.device_key,
            )
        )
        log_event(
            db,
            member,
            "publishing.draft_queued",
            attempt.id,
            device_key=data.device_key,
            plan_id=str(pid),
            batch_id=str(batch.id),
            row=n,
        )
    record(batch.id, count=len(data.plan_ids), device_key=data.device_key)
    # The session dependency commits at function scope before the background callback.
    background.add_task(draftpilot.enqueue, data.device_key)
    return center._batches(db, project.id, batch.id)[0]


class PublishedConfirmation(schema.Command):
    published_url: str | None = Field(None, max_length=2048)
    platform_video_id: str | None = Field(None, min_length=1, max_length=128, pattern=r"^[^\x00]+$")
    note: str | None = Field(None, max_length=500, pattern=r"^[^\x00]*$")

    @field_validator("published_url")
    @classmethod
    def check_link(cls, v):
        if v is None:
            return v
        u = urlsplit(v)
        if (
            u.scheme != "https"
            or not u.hostname
            or u.username is not None
            or u.password is not None
            or u.port == 0
            or not v.isprintable()
            or "\\" in v
            or any(c.isspace() for c in v)
        ):
            raise ValueError("请提供不含凭据的 HTTPS 作品链接。")
        return v


@router.post("/attempts/{attempt_id}/confirm-published")
def confirm_published(
    attempt_id: UUID, data: PublishedConfirmation, db: DB, member: Access
) -> schema.Item:
    require_editor(member)
    project, prior, record = center._command(db, member, data, "confirm_published", attempt_id)
    attempt = db.scalar(
        select(PublishAttempt)
        .join(PublishBatch)
        .join(PublishPlan, PublishPlan.id == PublishAttempt.plan_id)
        .where(
            PublishBatch.project_id == project.id,
            PublishPlan.project_id == project.id,
            PublishAttempt.id == attempt_id,
        )
    )
    if not attempt:
        raise HTTPException(404, "找不到本项目的交接记录。")
    if not prior:
        if attempt.status not in ("draft_saved", "exported"):
            raise HTTPException(409, "仅已存草稿或已导出的交接可登记公开发布。")
        plan = center._plan(db, project.id, attempt.plan_id)
        center._integrity(plan)
        if not plan.confirmed_at:
            raise HTTPException(409, "缺少 G3 确认。")
        attempt.published_at = now()
        attempt.published_url = data.published_url
        attempt.platform_video_id = data.platform_video_id
        attempt.status = "confirmed_sent"
        receipt = PublishReceipt(
            id=uuid4(),
            attempt_id=attempt_id,
            actor_id=member.user_id,
            reported=dict(
                outcome=attempt.status,
                manual=True,
                plan_id=str(plan.id),
                published_at=attempt.published_at.isoformat(),
                **data.model_dump(exclude={"request_id"}),
            ),
            reason=data.note or "操作者已核实公开发布。",
        )
        db.add(receipt)
        record(attempt.id, receipt_id=str(receipt.id), plan_id=str(plan.id), result=attempt.status)
    return next(
        i
        for i in center._batches(db, project.id, attempt.batch_id)[0].items
        if i.attempt_id == attempt.id
    )


@router.get("/attempts/{attempt_id}/screenshot", response_class=Response)
def screenshot(attempt_id: UUID, db: DB, member: Access, store: Store) -> Response:
    job = db.scalar(
        select(DraftPilotJob)
        .join(PublishAttempt)
        .join(PublishBatch)
        .where(
            DraftPilotJob.project_id == member.project_id,
            PublishBatch.project_id == member.project_id,
            DraftPilotJob.attempt_id == attempt_id,
        )
    )
    missing = HTTPException(404, "没有可查看的报错截图。")
    if not job or job.screenshot_storage_key != draftpilot.image_key(job):
        raise missing
    try:
        stream = store.open(job.screenshot_storage_key)
        first = stream.read(8)
        kind = image_type(first)
        if not kind or stream.seek(0, 2) > MAX_IMAGE:
            stream.close()
            raise missing
        stream.seek(0)
    except (ValueError, OSError):
        raise missing from None

    def chunks():
        with stream:
            left = MAX_IMAGE
            while left and (chunk := stream.read(min(CHUNK, left))):
                left -= len(chunk)
                yield chunk

    return StreamingResponse(chunks(), media_type=kind, headers=PRIVATE)
