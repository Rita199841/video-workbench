"""Offline publish center. G3 confirms one immutable revision, never a platform action."""

import json
from collections import defaultdict
from datetime import datetime
from hashlib import sha256
from tempfile import TemporaryFile
from typing import BinaryIO
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import publish_media, titles
from app import publish_schema as schema
from app.assets import Store
from app.auth import DB, Access, log_event, require_editor
from app.integrations import publish_pack as pack
from app.integrations import title_generation
from app.integrations import titles as rules
from app.media_response import PRIVATE, media_response
from app.models import (
    AuditEvent,
    DraftPilotJob,
    Member,
    Project,
    PublishAttempt,
    PublishBatch,
    PublishPlan,
    PublishReceipt,
    TitleCandidate,
    TrackAMix,
    now,
)
from app.title_production import Delivery

router = APIRouter(prefix="/projects/{project_id}/publishing", tags=["publishing"])
ACTION = "publishing.command"


def _digest(value: dict) -> str:
    return sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False, allow_nan=False).encode()
    ).hexdigest()


def _command(
    db: Session, member: Member, data: schema.Command, action: str, target: UUID | None = None
):
    # Same lock as selection, edits and generation. One request key across all commands.
    require_editor(member)
    if db.get_bind().dialect.name == "sqlite":
        db.execute(update(Project).where(Project.id == member.project_id).values(name=Project.name))
    project = titles._edit(db, member)
    fingerprint = _digest(
        {"action": action, "target": str(target), "body": data.model_dump(mode="json")}
    )
    event = db.scalar(
        select(AuditEvent).where(
            AuditEvent.project_id == project.id,
            AuditEvent.target_id == project.id,
            AuditEvent.action == ACTION,
            AuditEvent.request_key == str(data.request_id),
        )
    )
    if event and (event.actor_id != member.user_id or event.details["fingerprint"] != fingerprint):
        raise HTTPException(409, "请求编号已用于其他操作。请刷新后核对。")

    def record(resource: UUID, **fields):
        log_event(
            db,
            member,
            ACTION,
            project.id,
            request_key=str(data.request_id),
            operation=action,
            resource=str(resource),
            fingerprint=fingerprint,
            **fields,
        )
        db.flush()

    return project, UUID(event.details["resource"]) if event else None, record


def _plan(db: Session, pid: UUID, plan_id: UUID) -> PublishPlan:
    plan = db.scalar(
        select(PublishPlan).where(PublishPlan.id == plan_id, PublishPlan.project_id == pid)
    )
    if not plan:
        raise HTTPException(404, "找不到本项目的发布计划。")
    return plan


def _copy(project: Project, title: str, tags: list[str]) -> str:
    text = pack.caption(title, tags)
    # Keep joined emoji intact in the exact caption. Check words without joiners.
    title = title.replace("\u200d", "")
    issues = rules.blockers(title, tags, project.banned_words)
    issues.extend(
        title_generation.product_issues(project.product, title, tags, project.conflicting_terms)
    )
    if issues:
        raise HTTPException(422, " ".join(issues))
    return sha256(text.encode()).hexdigest()


def _source(db: Session, project: Project, row: TitleCandidate, target: Delivery) -> schema.Source:
    ref = titles._reference(db, project.id, row.reference_id)
    blockers = titles._view(row, project, ref).blockers
    try:
        meta = publish_media.metadata(db, project.id, row)
    except HTTPException as exc:
        blockers.append(str(exc.detail))
        meta = {"sha256": "", "size": 0}
    return schema.Source(
        candidate_id=row.id,
        output_version_id=row.output_version_id,
        line=target.view.line,
        label=target.view.label,
        title=row.title,
        hashtags=row.hashtags,
        version=row.version,
        video_sha256=meta["sha256"],
        video_size=meta["size"],
        blockers=blockers,
    )


def _current(db: Session, project: Project, cid: UUID) -> tuple[TitleCandidate, schema.Source]:
    row = titles._active(db, project.id, cid)
    if row.status != "selected":
        raise HTTPException(409, "请先为当前成片选定一条标题。")
    target = titles._target(db, project, row.output_version_id)
    source = _source(db, project, row, target)
    if source.blockers:
        raise HTTPException(409, " ".join(source.blockers))
    _bind_selections(db, project.id, {row.id: source})
    return row, source


def _bind_selections(db: Session, pid: UUID, sources: dict[UUID, schema.Source]) -> None:
    """Capture the selection events for provenance at creation only."""
    if not sources:
        return
    mix_runs = dict(
        db.execute(
            select(TitleCandidate.id, TrackAMix.run_id)
            .join(TrackAMix, TrackAMix.id == TitleCandidate.mix_id)
            .where(
                TitleCandidate.id.in_(sources),
                TitleCandidate.project_id == pid,
                TrackAMix.project_id == pid,
            )
        ).all()
    )
    events = db.execute(
        select(AuditEvent.action, AuditEvent.target_id, AuditEvent.id)
        .where(
            AuditEvent.project_id == pid,
            ((AuditEvent.action == "titles.select") & AuditEvent.target_id.in_(sources))
            | (
                (AuditEvent.action == "track_a.selected")
                & AuditEvent.target_id.in_(list(mix_runs.values()))
            ),
        )
        .order_by(AuditEvent.created_at, AuditEvent.id)
    )
    latest = {(event.action, event.target_id): str(event.id) for event in events}
    for cid, source in sources.items():
        chosen = latest.get(("titles.select", cid), "")
        video = latest.get(("track_a.selected", mix_runs.get(cid)), "")
        source.selection = chosen + "/" + video


def _signature(plan: PublishPlan) -> str:
    return _digest(
        dict(
            id=str(plan.id),
            version=plan.version,
            project=str(plan.project_id),
            candidate=str(plan.candidate_id),
            output=str(plan.output_version_id),
            snapshot=plan.snapshot,
        )
    )


def _integrity(plan: PublishPlan) -> None:
    if plan.digest != _signature(plan):
        raise HTTPException(409, "计划快照与确认摘要不一致。")
    publish_media.check_snapshot(plan)
    s = plan.snapshot
    caption = pack.caption(s["title"], s["hashtags"])
    if sha256(caption.encode()).hexdigest() != s["caption_sha256"]:
        raise HTTPException(409, "文案摘要已变化。请修订计划。")


def _issues(project: Project, plan: PublishPlan, *, scheduled=True) -> list[str]:
    s = plan.snapshot
    try:
        _integrity(plan)
        if s["product"] != project.product:
            return ["项目商品已变化。请修订计划并重做 G3。"]
        _copy(project, s["title"], s["hashtags"])
    except HTTPException as exc:
        return [str(exc.detail)]
    if scheduled and datetime.fromisoformat(s["scheduled_at"]) <= now():
        return ["排期已过。请更新排期后重新确认。"]
    return []


def _view(project: Project, plan: PublishPlan) -> schema.Plan:
    issues = []
    if plan.superseded_at:
        status = "superseded"
    else:
        issues = _issues(project, plan)
        status = "stale" if issues else "confirmed" if plan.confirmed_at else "draft"
    return schema.Plan(
        id=plan.id,
        root_id=plan.root_id,
        previous_id=plan.previous_id,
        candidate_id=plan.candidate_id,
        output_version_id=plan.output_version_id,
        version=plan.version,
        digest=plan.digest,
        created_at=plan.created_at,
        confirmed_at=plan.confirmed_at,
        status=status,
        blockers=issues,
        **plan.snapshot,
    )


def _sources(db: Session, project: Project) -> dict[UUID, schema.Source]:
    outputs = titles._deliveries(db, project)
    rows = db.scalars(
        select(TitleCandidate)
        .where(
            TitleCandidate.project_id == project.id,
            TitleCandidate.status == "selected",
            TitleCandidate.output_version_id.in_(outputs.keys()),
        )
        .order_by(TitleCandidate.created_at.desc())
    )
    sources = {row.id: _source(db, project, row, outputs[row.output_version_id]) for row in rows}
    return sources


def _verify(project: Project, plan: PublishPlan, *, approved=False) -> None:
    if plan.superseded_at or (approved and not plan.confirmed_at):
        raise HTTPException(409, "仅可使用当前版本。请先完成本计划的 G3。")
    if issues := _issues(project, plan):
        raise HTTPException(409, " ".join(issues))


def _batches(db: Session, pid: UUID, only: UUID | None = None) -> list[schema.Batch]:
    statement = select(PublishBatch).where(PublishBatch.project_id == pid)
    if only:
        statement = statement.where(PublishBatch.id == only)
    batches = list(db.scalars(statement.order_by(PublishBatch.created_at.desc())))
    if not batches:
        if only:
            raise HTTPException(404, "找不到本项目的导出批次。")
        return []
    items = defaultdict(list)
    rows = db.execute(
        select(PublishAttempt, PublishPlan)
        .join(PublishPlan, PublishAttempt.plan_id == PublishPlan.id)
        .where(PublishPlan.project_id == pid, PublishAttempt.batch_id.in_([b.id for b in batches]))
        .order_by(PublishAttempt.row)
    ).all()
    reports = defaultdict(list)
    for event in db.scalars(
        select(PublishReceipt)
        .where(PublishReceipt.attempt_id.in_([a.id for a, _ in rows]))
        .order_by(PublishReceipt.created_at)
    ):
        reports[event.attempt_id].append(
            schema.Receipt(
                id=event.id,
                created_at=event.created_at,
                outcome=event.reported["outcome"],
                reason=event.reason,
            )
        )
    jobs = {
        j.attempt_id: j
        for j in db.scalars(
            select(DraftPilotJob).where(
                DraftPilotJob.project_id == pid,
                DraftPilotJob.attempt_id.in_([a.id for a, _ in rows]),
            )
        )
    }
    for attempt, plan in rows:
        job = jobs.get(attempt.id)
        s = plan.snapshot
        items[attempt.batch_id].append(
            schema.Item(
                attempt_id=attempt.id,
                plan_id=plan.id,
                row=attempt.row,
                account=s["account"],
                video_sha256=s["video_sha256"],
                caption_sha256=s["caption_sha256"],
                status=attempt.status,
                receipts=reports[attempt.id],
                delivery_channel=attempt.delivery_channel,
                device_key=attempt.device_key,
                published_url=attempt.published_url,
                platform_video_id=attempt.platform_video_id,
                published_at=attempt.published_at,
                job_id=job.job_id if job else None,
                job_status=job.status if job else None,
                actual_duration=job.actual_duration if job else None,
                expected_duration=job.expected_duration if job else None,
                has_screenshot=bool(job and job.screenshot_storage_key),
            )
        )
    return [schema.Batch(id=b.id, created_at=b.created_at, items=items[b.id]) for b in batches]


@router.get("")
def center(db: DB, member: Access, response: Response) -> schema.Center:
    response.headers.update(PRIVATE)
    project = db.get_one(Project, member.project_id)
    sources = _sources(db, project)
    plans = db.scalars(
        select(PublishPlan)
        .where(PublishPlan.project_id == project.id)
        .order_by(PublishPlan.created_at.desc())
    )
    return schema.Center(
        sources=list(sources.values()),
        plans=[_view(project, p) for p in plans],
        batches=_batches(db, project.id),
    )


@router.post("/plans", status_code=201)
def save(db: DB, member: Access, data: schema.Save) -> schema.Plan:
    return save_plan(db, member, data)


def save_plan(db, member, data, device=None):
    project, prior, record = _command(
        db, member, data, "save" if not device else "channel." + device.key
    )
    if prior:
        return _view(project, _plan(db, project.id, prior))
    row, source = _current(db, project, data.candidate_id)
    if data.scheduled_at <= now():
        raise HTTPException(422, "排期须晚于当前时间。")
    caption_hash = _copy(project, data.title, data.hashtags)
    previous = _plan(db, project.id, data.previous_id) if data.previous_id else None
    key = data.account.removeprefix("@").lower()
    if previous:
        if previous.superseded_at or previous.output_version_id != row.output_version_id:
            raise HTTPException(409, "原版本已更换或成片不一致。请刷新并核对。")
        if db.scalar(
            select(PublishAttempt.id).where(
                PublishAttempt.plan_id == previous.id,
                PublishAttempt.delivery_channel == "draftpilot",
                PublishAttempt.status.in_(["push_queued", "pushing", "needs_review"]),
            )
        ):
            raise HTTPException(409, "请先完成在途草稿交接或核实手机结果。")
        previous.superseded_at = now()
        db.flush()
    if db.scalar(
        select(PublishPlan.id).where(
            PublishPlan.project_id == project.id,
            PublishPlan.output_version_id == row.output_version_id,
            PublishPlan.account_key == key,
            PublishPlan.superseded_at.is_(None),
        )
    ):
        raise HTTPException(409, "同一成片在此账号已有计划。请修订该计划。")
    pid = uuid4()
    plan = PublishPlan(
        id=pid,
        root_id=previous.root_id if previous else pid,
        previous_id=data.previous_id,
        version=previous.version + 1 if previous else 1,
        project_id=project.id,
        actor_id=member.user_id,
        candidate_id=row.id,
        output_version_id=row.output_version_id,
        account_key=key,
        video_storage_key=publish_media.storage_key(project.id, row.output_version_id, source.line),
        snapshot=dict(
            line=source.line,
            label=source.label,
            video_sha256=source.video_sha256,
            video_size=source.video_size,
            product=project.product,
            selection=source.selection,
            account="@" + data.account.removeprefix("@"),
            title=data.title,
            hashtags=data.hashtags,
            caption_sha256=caption_hash,
            product_url=data.product_url,
            scheduled_at=data.scheduled_at.isoformat(),
        ),
    )
    if device:
        plan.snapshot.update(
            device_key=device.key,
            channel_name=device.channel_name or device.label,
            platform=device.platform,
        )
    plan.digest = _signature(plan)
    db.add(plan)
    record(plan.id, version=plan.version, digest=plan.digest)
    return _view(project, plan)


@router.get("/plans/{plan_id}/video", response_class=Response)
def preview(plan_id: UUID, request: Request, db: DB, member: Access, store: Store) -> Response:
    project = db.get_one(Project, member.project_id)
    plan = _plan(db, project.id, plan_id)
    _verify(project, plan)
    return media_response(request, lambda out: publish_media.read_video(store, plan, out))


@router.post("/plans/{plan_id}/confirm")
def confirm(
    plan_id: UUID, db: DB, member: Access, store: Store, data: schema.Confirm
) -> schema.Plan:
    project, prior, record = _command(db, member, data, "confirm", plan_id)
    plan = _plan(db, project.id, plan_id)
    if not prior:
        if plan.confirmed_at or data.digest != plan.digest:
            raise HTTPException(409, "本版本已确认或确认内容有变。请刷新核对。")
        _verify(project, plan)
        publish_media.read_video(store, plan)
        plan.confirmed_at, plan.confirmed_by, plan.checks = (
            now(),
            member.user_id,
            data.checks.model_dump(by_alias=True),
        )
        record(plan.id, digest=plan.digest)
    return _view(project, plan)


def _archive(
    db: Session,
    store: Store,
    project: Project,
    batch: schema.Batch,
    output: BinaryIO,
    *,
    replay: bool,
) -> None:
    if any(item.delivery_channel != "offline_zip" for item in batch.items):
        raise HTTPException(409, "手机批次不能作为离线 ZIP 下载。")
    if not batch.items:
        raise HTTPException(409, "批次缺少有效任务。")
    records = []
    for item in batch.items:
        plan = _plan(db, project.id, item.plan_id)
        if replay:
            # Existing handoffs are ordered historical records, not new authorizations.
            if not plan.confirmed_at:
                raise HTTPException(409, "原交接缺少 G3 确认。")
            _integrity(plan)
        else:
            _verify(project, plan, approved=True)
        records.append(
            dict(
                attempt_id=str(item.attempt_id),
                plan_id=str(plan.id),
                candidate_id=str(plan.candidate_id),
                output_version_id=str(plan.output_version_id),
                version=plan.version,
                storage_key=plan.video_storage_key,
                **plan.snapshot,
            )
        )
    pack.pack(batch.id, records, store, output)


@router.post("/exports", status_code=201)
def export(db: DB, member: Access, store: Store, data: schema.Export) -> schema.Batch:
    project, prior, record = _command(db, member, data, "export")
    if prior:
        return _batches(db, project.id, prior)[0]
    for pid in data.plan_ids:
        _plan(db, project.id, pid)
    if db.scalar(
        select(PublishAttempt.id)
        .where(
            PublishAttempt.plan_id.in_(data.plan_ids),
            PublishAttempt.status.not_in(("failed", "retry_allowed")),
        )
        .limit(1)
    ):
        raise HTTPException(409, "计划已有交接记录。请查看原批次或核实待处理的回执。")
    batch = PublishBatch(project_id=project.id, actor_id=member.user_id)
    db.add(batch)
    db.flush()
    for n, pid in enumerate(data.plan_ids, 1):
        db.add(PublishAttempt(batch_id=batch.id, plan_id=pid, row=n))
    db.flush()
    result = _batches(db, project.id, batch.id)[0]
    # A failed check rolls back the whole transaction. No server-side package copy.
    with TemporaryFile() as output:
        _archive(db, store, project, result, output, replay=False)
    record(batch.id, count=len(data.plan_ids))
    return result


@router.get("/exports/{batch_id}/download", response_class=Response)
def download(batch_id: UUID, db: DB, member: Access, store: Store) -> Response:
    require_editor(member)
    project = db.get_one(Project, member.project_id)
    batch = _batches(db, project.id, batch_id)[0]
    return media_response(
        None,
        lambda out: _archive(db, store, project, batch, out, replay=True),
        "application/zip",
        disposition=f'attachment; filename="handoff-{batch_id}.zip"',
    )


def _outcome(
    project: Project, plan: PublishPlan, attempt: PublishAttempt, data: schema.Simulate
) -> tuple[str, str]:
    if (
        data.plan_id != plan.id
        or data.video_sha256 != plan.snapshot["video_sha256"]
        or data.caption_sha256 != plan.snapshot["caption_sha256"]
    ):
        return "needs_review", "计划版本、视频或文案摘要不一致。请人工核实。"
    if plan.superseded_at or not plan.confirmed_at:
        return "needs_review", "旧版本的回执。请核实实际操作。"
    if _issues(project, plan, scheduled=False):
        return "needs_review", "交接内容有变化。请核实。"
    if data.outcome == "timeout":
        return "needs_review", "模拟超时。结果未知。禁止自动重试。"
    status = "simulated" if data.outcome == "success" else "failed"
    if attempt.status not in ("exported", status):
        return "needs_review", "已有待核或冲突回执。请保留历史并人工核实。"
    return (
        status,
        "模拟成功。未连接设备或发布。"
        if status == "simulated"
        else "模拟失败。允许手动新建交接尝试。",
    )


@router.post("/attempts/{attempt_id}/receipts")
def simulate(attempt_id: UUID, db: DB, member: Access, data: schema.Simulate) -> schema.Item:
    project, prior, record = _command(db, member, data, "simulate", attempt_id)
    attempt = db.scalar(
        select(PublishAttempt)
        .join(PublishBatch, PublishBatch.id == PublishAttempt.batch_id)
        .where(PublishBatch.project_id == project.id, PublishAttempt.id == attempt_id)
    )
    if not attempt:
        raise HTTPException(404, "找不到本项目的交接尝试。")
    if attempt.delivery_channel != "offline_zip" or db.scalar(
        select(PublishAttempt.id).where(
            PublishAttempt.plan_id == attempt.plan_id,
            PublishAttempt.delivery_channel == "draftpilot",
        )
    ):
        raise HTTPException(409, "手机交接不接受模拟回执。")
    plan = _plan(db, project.id, attempt.plan_id)
    if not prior:
        if attempt.status == "confirmed_sent":
            raise HTTPException(409, "已人工确认发出。不能再添加模拟回执。")
        previous_status = attempt.status
        attempt.status, reason = _outcome(project, plan, attempt, data)
        if previous_status in ("failed", "retry_allowed") and attempt.status == "needs_review":
            # A later report casts doubt on the failure that allowed this retry.
            for retry in db.scalars(
                select(PublishAttempt).where(
                    PublishAttempt.plan_id == plan.id,
                    PublishAttempt.id != attempt.id,
                    PublishAttempt.status.not_in(("failed", "retry_allowed", "confirmed_sent")),
                )
            ):
                retry.status = "needs_review"
                log_event(
                    db,
                    member,
                    "publishing.retry_conflict",
                    retry.id,
                    earlier_attempt=str(attempt.id),
                )
        receipt = PublishReceipt(
            id=uuid4(),
            attempt_id=attempt.id,
            actor_id=member.user_id,
            reported=data.model_dump(mode="json", exclude={"request_id"}),
            reason=reason,
        )
        db.add(receipt)
        record(attempt.id, receipt_id=str(receipt.id), result=attempt.status)
    batch = _batches(db, project.id, attempt.batch_id)[0]
    return next(item for item in batch.items if item.attempt_id == attempt.id)


@router.post("/attempts/{attempt_id}/resolve")
def resolve(
    attempt_id: UUID, db: DB, member: Access, data: schema.Resolve, background: BackgroundTasks
) -> schema.Item:
    """Record a human finding only. Retry still needs a fresh, valid export."""
    project, prior, record = _command(db, member, data, "resolve", attempt_id)
    attempt = db.scalar(
        select(PublishAttempt)
        .join(PublishBatch)
        .where(PublishBatch.project_id == project.id, PublishAttempt.id == attempt_id)
    )
    if not attempt:
        raise HTTPException(404, "找不到本项目的交接尝试。")
    if not prior:
        if attempt.status != "needs_review":
            raise HTTPException(409, "仅可核实待核的交接尝试。")
        attempt.status = data.outcome
        if data.outcome == "confirmed_sent":
            attempt.published_at = now()
        if attempt.delivery_channel == "draftpilot":
            from app.harness.draftpilot import enqueue

            background.add_task(enqueue, attempt.device_key)
        receipt = PublishReceipt(
            id=uuid4(),
            attempt_id=attempt.id,
            actor_id=member.user_id,
            reported={"outcome": data.outcome, "manual": True, "plan_id": str(attempt.plan_id)},
            reason=data.reason,
        )
        db.add(receipt)
        record(
            attempt.id,
            receipt_id=str(receipt.id),
            previous_status="needs_review",
            result=attempt.status,
            reason=data.reason,
            plan_id=str(attempt.plan_id),
        )
    batch = _batches(db, project.id, attempt.batch_id)[0]
    return next(item for item in batch.items if item.attempt_id == attempt.id)
