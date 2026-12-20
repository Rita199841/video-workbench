"""Explicit, project-scoped reference acquisition. No Internet calls in the API process."""

from datetime import timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Access, Account, log_event, membership, require_editor
from app.core.config import get_settings
from app.harness.paid import lock_editor
from app.integrations import tokfetch
from app.models import Asset, AssetVersion, Member, Project, ResearchItem, Upload, now
from app.models import ResearchDownload as Job
from app.publish_schema import Instant
from app.research import Source, source_key

router = APIRouter(prefix="/research", tags=["research"])


class Submit(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_id: UUID
    request_id: UUID = Field(default_factory=uuid4)
    research_item_id: UUID | None = None
    url: str | None = None


class Download(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    request_id: UUID
    requested_item_id: UUID | None
    research_item_id: UUID | None
    asset_id: UUID | None
    status: str
    metadata_json: dict
    error: str | None
    created_at: Instant
    updated_at: Instant


def dispatch(bind, jid):
    from app.workers.tasks import download_reference

    try:
        download_reference.delay(str(jid))
    except Exception:
        with Session(bind) as db, db.begin():
            db.execute(
                update(Job)
                .filter_by(id=jid, status="queued")
                .values(status="failed", error="任务队列不可用。请重试。")
            )


@router.post("/download", status_code=202)
def submit(data: Submit, db: DB, account: Account, background: BackgroundTasks) -> Download:
    pid = data.project_id
    member = membership(pid, db, account)
    require_editor(member)
    url = data.url
    if data.research_item_id:
        item = db.get(ResearchItem, data.research_item_id)
        if not item or item.project_id != pid:
            raise HTTPException(404, "参考项不存在。")
        url = url or item.source_url
    try:
        url = str(Source(source_url=tokfetch.validate_url(url)).source_url)
        tokfetch.validate_url(url)
    except ValueError:
        raise HTTPException(422, "请提供有效的公开 HTTP(S) 视频链接。") from None
    if data.research_item_id and source_key(url) != item.source_key:
        raise HTTPException(422, "参考项与来源不一致。")
    db.execute(select(Project.id).filter_by(id=pid).with_for_update(key_share=True))
    job = db.scalar(select(Job).filter_by(project_id=pid, request_id=data.request_id))
    if job:
        if (job.source_url, job.requested_item_id, job.actor_id) != (
            url,
            data.research_item_id,
            member.user_id,
        ):
            raise HTTPException(409, "下载请求编号已占用。")
        return Download.model_validate(job)
    job = Job(
        project_id=pid,
        source_url=url,
        actor_id=member.user_id,
        request_id=data.request_id,
        requested_item_id=data.research_item_id,
    )
    db.add(job)
    db.flush()
    log_event(db, member, "research.download_requested", job.id)
    background.add_task(dispatch, db.get_bind(), job.id)
    return Download.model_validate(job)


@router.get("/downloads")
def jobs(db: DB, member: Access) -> list[Download]:
    return db.scalars(
        select(Job)
        .filter_by(project_id=member.project_id)
        .order_by(Job.created_at.desc())
        .limit(100)
    ).all()


@router.get("/downloads/{job_id}")
def detail(job_id: UUID, db: DB, account: Account) -> Download:
    job = db.get(Job, job_id)
    if not job:
        raise HTTPException(404, "下载任务不存在。")
    membership(job.project_id, db, account)
    return job


def _existing(db, pid, meta, path, store):
    candidates = db.execute(
        select(AssetVersion, ResearchItem)
        .join(Asset, Asset.id == AssetVersion.asset_id)
        .join(ResearchItem, ResearchItem.asset_version_id == AssetVersion.id)
        .where(
            Asset.project_id == pid,
            ResearchItem.project_id == pid,
            Asset.scope == "reference_only",
            (AssetVersion.sha256 == meta["sha256"])
            | (
                (AssetVersion.dhash == meta["dhash"])
                & (AssetVersion.duration_ms == meta["duration_ms"])
            ),
        )
        .order_by((AssetVersion.sha256 == meta["sha256"]).desc())
    )
    for version, item in candidates:
        if version.sha256 == meta["sha256"]:
            assets.checked_copy(store, version.storage_key, version.size_bytes, version.sha256)
            return version, item, "sha256"
        # A single dHash collision (e.g. two solid openings) must not discard a different clip.
        if tokfetch.same_content(store, version, path):
            return version, item, "dhash"
    return None


def _register(db, store, job, member, meta, path):
    matched = _existing(db, job.project_id, meta, path, store)
    if matched:
        version, item, kind = matched
        asset_id = version.asset_id
        meta["reused_by"] = kind
    else:
        ticket = assets.start(
            assets.StartUpload(
                project_id=job.project_id,
                name=f"reference-{job.id}.mp4",
                size_bytes=meta["size_bytes"],
                reference_url=job.source_url,
            ),
            db,
            member,
        )
        upload = db.get_one(Upload, ticket.id)
        upload.sha256 = meta["sha256"]
        key = assets.staging(upload)
        try:
            with path.open("rb") as handle:
                store.put(key, handle)
            db.flush()
            saved = assets.complete(upload.id, db, member, store, BackgroundTasks())
        finally:
            store.delete(key)
        asset_id = saved.id
        item = db.scalars(select(ResearchItem).filter_by(asset_version_id=saved.version_id)).one()
    job.asset_id = asset_id
    job.research_item_id = item.id
    job.metadata_json = meta
    job.status = "succeeded"
    log_event(
        db,
        member,
        "research.download_completed",
        job.id,
        research_item_id=str(item.id),
        asset_id=str(asset_id),
    )


def execute(db, store, jid, downloader=None):
    with db.begin():
        url = db.scalar(
            update(Job)
            .filter_by(id=jid, status="queued")
            .values(status="running")
            .returning(Job.source_url)
        )
        if not url:
            return
    try:
        with db.begin():
            job = db.get_one(Job, jid)
            lock_editor(db, job.project_id, job.actor_id)
        cfg = get_settings()
        limit = min(cfg.max_upload_mb, cfg.tokfetch_max_mb) * 1024**2
        with TemporaryDirectory(prefix="reference-") as root:
            file = Path(root) / "source.mp4"
            (downloader or tokfetch.download)(tokfetch.validate_url(url), file, limit)
            meta = tokfetch.inspect_file(file, limit, cfg.tokfetch_max_seconds)
            with db.begin():
                job = db.get_one(Job, jid, with_for_update=True)
                if job.status != "running":
                    return
                db.execute(
                    select(Project.id).filter_by(id=job.project_id).with_for_update(key_share=True)
                )
                lock_editor(db, job.project_id, job.actor_id)
                member = db.get_one(Member, (job.project_id, job.actor_id))
                _register(db, store, job, member, meta, file)
    except Exception:
        with db.begin():
            job = db.get_one(Job, jid)
            job.status = "failed"
            job.error = "下载、权限或媒体校验失败。请核实公开链接、文件大小和时长。"
            log_event(
                db,
                db.get(Member, (job.project_id, job.actor_id))
                or Member(project_id=job.project_id, user_id=job.actor_id),
                "research.download_failed",
                jid,
            )


def expire(db):
    db.execute(
        update(Job)
        .where(Job.status.in_(("queued", "running")), Job.updated_at < now() - timedelta(hours=1))
        .values(status="failed", error="任务超时。请重新提交。")
    )
