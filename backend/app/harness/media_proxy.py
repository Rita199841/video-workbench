"""Project-scoped, on-demand preview derivatives. No model calls or changes to originals."""

from datetime import UTC, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, HTTPException, Response
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Access, log_event, require_editor
from app.harness.paid import lock_editor
from app.integrations.media_prep import probe_video, proxy, sha256_file
from app.integrations.storage import StorageAdapter
from app.media_response import checked_copy
from app.models import Asset, AssetVersion, AuditEvent, Member, now

router = APIRouter(tags=["assets"])
QUEUED = "asset.proxy_queued"
STARTED = "asset.proxy_started"
READY = "asset.proxy_ready"
FAILED = "asset.proxy_failed"
# Longer than the worker's hard limit. A later POST can replace lost deliveries.
LEASE = timedelta(minutes=20)


class ProxyStatus(BaseModel):
    asset_version_id: UUID
    status: Literal["queued", "processing", "ready"]


def _lock_version(db: Session, pid: UUID, vid: UUID) -> AssetVersion:
    row = db.scalar(
        select(AssetVersion)
        .join(Asset)
        .where(Asset.project_id == pid, AssetVersion.id == vid)
        .execution_options(populate_existing=True)
        .with_for_update(of=AssetVersion)
    )
    if row is None:
        raise assets.preview_denied()
    # Reuse the signed preview boundary, including the canonical project/asset/version key.
    return assets.preview_version(db, vid)[1]


def _latest(db: Session, pid: UUID, vid: UUID) -> AuditEvent | None:
    return db.scalar(
        select(AuditEvent)
        .filter_by(project_id=pid, target_id=vid)
        .where(AuditEvent.action.in_((QUEUED, STARTED, READY, FAILED)))
        .order_by(AuditEvent.created_at.desc())
        .limit(1)
    )


def _valid(store: StorageAdapter, version: AssetVersion) -> bool:
    if version.proxy_720 is None:
        return False
    try:
        checked_copy(store, *assets.preview_target(version))
        return True
    except (HTTPException, OSError, RuntimeError, ValueError):
        return False


def _fail(db: Session, pid: UUID, vid: UUID, ticket: str, reason: str) -> None:
    db.rollback()
    with db.begin():
        db.scalar(select(AssetVersion.id).filter_by(id=vid).with_for_update())
        last = _latest(db, pid, vid)
        if last and last.request_key == ticket and last.action in (QUEUED, STARTED):
            actor = Member(project_id=pid, user_id=last.actor_id)
            log_event(db, actor, FAILED, vid, request_key=ticket, reason=reason)


@router.post(
    "/projects/{project_id}/assets/{asset_version_id}/proxy",
    status_code=202,
    responses={200: {"model": ProxyStatus, "description": "Verified existing proxy"}},
)
def request_proxy(
    project_id: UUID,
    asset_version_id: UUID,
    db: DB,
    member: Access,
    store: assets.Store,
    response: Response,
) -> ProxyStatus:
    status, ticket = prepare(db, member, store, asset_version_id)
    if status.status == "ready":
        response.status_code = 200
    if ticket:
        db.commit()
        dispatch(db, project_id, asset_version_id, ticket)
    return status


def prepare(
    db: Session, member: Member, store: StorageAdapter, vid: UUID
) -> tuple[ProxyStatus, str | None]:
    """Register in the caller transaction. Dispatch only after it commits."""
    require_editor(member)
    project_id = member.project_id
    version = _lock_version(db, project_id, vid)
    if _valid(store, version):
        return ProxyStatus(asset_version_id=vid, status="ready"), None
    last = _latest(db, project_id, vid)
    if last and last.action in (QUEUED, STARTED):
        created = (
            last.created_at.replace(tzinfo=UTC) if not last.created_at.tzinfo else last.created_at
        )
        if now() - created < LEASE:
            return ProxyStatus(
                asset_version_id=vid, status="queued" if last.action == QUEUED else "processing"
            ), None
    ticket = str(uuid4())
    log_event(db, member, QUEUED, vid, request_key=ticket)
    return ProxyStatus(asset_version_id=vid, status="queued"), ticket


def dispatch(db: Session, project_id: UUID, vid: UUID, ticket: str) -> None:
    from app.workers.tasks import generate_proxy

    try:
        generate_proxy.apply_async(args=[str(project_id), str(vid), ticket], retry=False)
    except Exception:
        _fail(db, project_id, vid, ticket, "broker")
        raise HTTPException(503, "代理转码队列不可用。请重试。") from None


def execute(db: Session, store: StorageAdapter, pid: UUID, vid: UUID, ticket: str) -> None:
    """Only the active ticket may publish. Hold no transaction during copy or FFmpeg."""
    try:
        with db.begin():
            version = _lock_version(db, pid, vid)
            last = _latest(db, pid, vid)
            if not last or last.request_key != ticket or last.action != QUEUED:
                return
            uid = last.actor_id
            lock_editor(db, pid, uid)
            actor = Member(project_id=pid, user_id=uid)
            if _valid(store, version):
                log_event(db, actor, READY, vid, request_key=ticket, reused=True)
                return
            original = (version.storage_key, version.size_bytes, version.sha256)
            log_event(db, actor, STARTED, vid, request_key=ticket)

        with TemporaryDirectory(prefix="media-proxy-") as folder:
            source, output = Path(folder) / "original.mp4", Path(folder) / "preview.mp4"
            with source.open("wb") as target:
                checked_copy(store, *original, target)
            artifact = proxy.build_proxy(probe_video(source), output)
            assets.check_upload_size(artifact.size_bytes)
            digest = sha256_file(output)
            with db.begin():
                version = _lock_version(db, pid, vid)
                last = _latest(db, pid, vid)
                if not last or last.request_key != ticket or last.action != STARTED:
                    return
                lock_editor(db, pid, uid)
                if original != (version.storage_key, version.size_bytes, version.sha256):
                    raise ValueError("Source version changed")
                key = assets.proxy_key(version)
                with output.open("rb") as data:
                    store.put(key, data)
                checked_copy(store, key, artifact.size_bytes, digest)
                version.proxy_720 = {"key": key, "size": artifact.size_bytes, "sha256": digest}
                log_event(
                    db,
                    actor,
                    READY,
                    vid,
                    request_key=ticket,
                    size=artifact.size_bytes,
                    sha256=digest,
                )
    except Exception as exc:
        _fail(db, pid, vid, ticket, type(exc).__name__)
        raise RuntimeError("Media proxy generation failed") from None
