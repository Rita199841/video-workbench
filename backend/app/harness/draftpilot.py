"""Durable device queue. A message wakes a slot, it never replays a running job."""

import logging
from datetime import timedelta
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import publish_media, publishing
from app.auth import log_event
from app.harness.paid import lock_editor
from app.integrations import draftpilot as dp
from app.integrations.draftpilot.client import UNKNOWN, image_type, public_error
from app.integrations.media_prep import probe_video
from app.integrations.publish_pack import caption
from app.integrations.storage import StorageAdapter
from app.models import DraftPilotJob as Job
from app.models import (
    Member,
    Project,
    PublishAttempt,
    PublishBatch,
    PublishPlan,
    PublishReceipt,
    now,
)

logger = logging.getLogger(__name__)
LEASE = timedelta(minutes=20)


def image_key(job):
    return f"projects/{job.project_id}/draftpilot/{job.id}/failure"


def enqueue(key: str):
    from app.workers.tasks import send_draft

    try:
        send_draft.apply_async(args=[key], queue="draftpilot_push", retry=False)
    except Exception:
        # Delivery to the broker may have succeeded. Never send a duplicate.
        logger.error("DraftPilot broker dispatch unconfirmed")


def _finish(db, job, result, store=None):
    attempt = db.get_one(PublishAttempt, job.attempt_id, with_for_update=True)
    batch = db.get_one(PublishBatch, attempt.batch_id)
    if attempt.status not in ("pushing", "push_queued"):
        result = dp.Result("needs_review", error=UNKNOWN)
    if result.screenshot and result.status == "failed" and image_type(result.screenshot):
        try:
            store.put(image_key(job), BytesIO(result.screenshot))
            job.screenshot_storage_key = image_key(job)
        except (ValueError, OSError):
            logger.warning("Failed to store diagnostic screenshot")
    attempt.status = "draft_saved" if result.status == "success" else result.status
    job.status = result.status
    job.finished_at = now()
    job.lease_expires_at = None
    job.actual_duration = result.actual_duration
    job.error = public_error(result.error) if result.error else ""
    details = dict(
        outcome=result.status if result.status != "needs_review" else "timeout",
        status=attempt.status,
        job_id=job.job_id,
        device_key=job.device_key,
        actual_duration=job.actual_duration,
        expected_duration=job.expected_duration,
        has_screenshot=bool(job.screenshot_storage_key),
        error=job.error,
    )
    db.add(
        PublishReceipt(
            attempt_id=attempt.id,
            actor_id=batch.actor_id,
            reported=details,
            reason=job.error or "手机已保存草稿。尚未确认公开发布。",
        )
    )
    log_event(
        db,
        Member(project_id=job.project_id, user_id=batch.actor_id),
        "publishing.draft_result",
        attempt.id,
        **details,
    )
    db.flush()


def recover(db: Session):
    """Close abandoned leases without dispatching any mobile operation."""
    ts = now()
    expired = (
        select(Job)
        .where(
            ((Job.status == "running") & (Job.lease_expires_at <= ts))
            | ((Job.status == "queued") & (Job.created_at < ts - timedelta(hours=2)))
        )
        .with_for_update(skip_locked=True)
    )
    for job in db.scalars(expired):
        result = (
            dp.Result("needs_review", error=UNKNOWN)
            if job.status == "running"
            else dp.Result("failed", error="排队超时。未启动手机推送。")
        )
        _finish(db, job, result)


def _queue(key):
    return (
        select(Job.id)
        .join(PublishAttempt, PublishAttempt.id == Job.attempt_id)
        .join(PublishBatch, PublishBatch.id == PublishAttempt.batch_id)
        .where(
            Job.device_key == key, Job.status == "queued", PublishAttempt.status == "push_queued"
        )
        .order_by(PublishBatch.created_at, PublishBatch.id, PublishAttempt.row)
        .limit(1)
    )


def claim(db: Session, key: str):
    # Close the slot to new work after an uncertain execution until a human resolves it.
    blocked = (
        select(PublishAttempt.id)
        .where(
            PublishAttempt.device_key == key, PublishAttempt.status.in_(["pushing", "needs_review"])
        )
        .exists()
    )
    if db.scalar(select(blocked)):
        return None
    jid = db.scalar(_queue(key))
    if not jid:
        return None
    ts = now()
    try:
        with db.begin_nested():
            chosen = db.scalar(
                update(Job)
                .where(Job.id == jid, Job.status == "queued", ~blocked)
                .values(status="running", started_at=ts, lease_expires_at=ts + LEASE)
                .returning(Job)
                .execution_options(synchronize_session=False, populate_existing=True)
            )
    except IntegrityError:
        # The partial unique index serializes two projects targeting the same slot.
        return None
    if chosen is None:
        return None
    attempt = db.get_one(PublishAttempt, chosen.attempt_id, with_for_update=True)
    batch = db.get_one(PublishBatch, attempt.batch_id)
    attempt.status = "pushing"
    log_event(
        db,
        Member(project_id=batch.project_id, user_id=batch.actor_id),
        "publishing.draft_started",
        attempt.id,
        job_id=chosen.job_id,
        device_key=key,
    )
    return jid


def _verified(db, job):
    attempt = db.get_one(PublishAttempt, job.attempt_id)
    batch = db.get_one(PublishBatch, attempt.batch_id)
    plan = db.get_one(PublishPlan, attempt.plan_id)
    project = db.get_one(Project, job.project_id)
    if not (
        project.id == batch.project_id == plan.project_id
        and attempt.delivery_channel == "draftpilot"
        and attempt.device_key == job.device_key
        and attempt.status == "pushing"
        and plan.confirmed_by
        and plan.checks
        and all(
            plan.checks.get(k) is True
            for k in ("video", "account", "copy", "tags", "product", "schedule")
        )
    ):
        raise ValueError("Invalid handoff")
    lock_editor(db, project.id, batch.actor_id)
    publishing._verify(project, plan, approved=True)
    return plan


def execute(
    db: Session, store: StorageAdapter, key: str, client: dp.DraftPilotClient | None = None
):
    with db.begin():
        recover(db)
        jid = claim(db, key)
    if jid is None:
        return
    started = False
    try:
        with TemporaryDirectory() as folder:
            path = Path(folder) / "delivery.mp4"
            with db.begin():
                job = db.get_one(Job, jid)
                plan = _verified(db, job)
                # Retain a detached immutable copy. Never hold a DB lock across media or HTTP.
                db.expunge(plan)
                token = job.job_id
            with path.open("wb") as target:
                publish_media.read_video(store, plan, target)
            meta = probe_video(path)
            snap = plan.snapshot
            if meta.sha256 != snap["video_sha256"]:
                raise ValueError
            delivery = dp.Transfer(
                token,
                path,
                snap["video_size"],
                meta.sha256,
                caption(snap["title"], snap["hashtags"]),
                meta.duration_ms / 1000,
            )
            if client is None or snap.get("device_key"):
                device = dp.devices()[key]
                if not device.matches(plan):
                    raise ValueError("渠道已变更")
                client = client or dp.AScriptDraftPilotClient(device)
            with db.begin():
                job = db.get_one(Job, jid, with_for_update=True)
                if job.status != "running":
                    return
                current = _verified(db, job)
                if current.digest != plan.digest or current.id != plan.id:
                    raise ValueError
                job.expected_duration = delivery.duration
            started = True
            result = client.push(delivery)
    except Exception as exc:
        # Do not persist device URLs, local file names or raw transport exception text.
        reason = "G3、素材完整性、设备配置或权限复核未通过。未推送。"
        if isinstance(exc, HTTPException) and not started:
            reason = str(exc.detail)
        result = (
            dp.Result("needs_review", error=UNKNOWN)
            if started
            else dp.Result("failed", error=reason)
        )
    with db.begin():
        job = db.get_one(Job, jid, with_for_update=True)
        if job.status != "running":
            return
        if job.lease_expires_at.replace(tzinfo=now().tzinfo) <= now():
            result = dp.Result("needs_review", error=UNKNOWN)
        _finish(db, job, result, store)
        more = result.status != "needs_review" and db.scalar(_queue(key))
    if more:
        enqueue(key)
