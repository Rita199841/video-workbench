"""Local-only review production. Never expose source paths or accept client-authored SVML."""

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, ConfigDict
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, research
from app.auth import DB, Account, log_event, membership, require_editor
from app.core.config import PROJECT_ROOT
from app.harness import paid, storyboard
from app.harness.analysis_schema import Approval, Input, Timestamp
from app.integrations import hypit
from app.integrations.storage import StorageAdapter
from app.media_response import PRIVATE, media_response
from app.models import AssetVersion, Member, RenderRun, StoryboardRun, now

router = APIRouter(tags=["hypit-render"])
PATH = "/storyboards/{run_id}/renders"
QUEUE_TTL = timedelta(minutes=15)
RUN_TTL = timedelta(minutes=30)
FILES = {
    "video": ("final.mp4", 64 * 1024**2),
    "svml": ("main.svml", 1024**2),
    "project": ("project.zip", 832 * 1024**2),
}
logger = logging.getLogger(__name__)


class RenderSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=PROJECT_ROOT / ".env", extra="ignore")
    hypit_render_enabled: str = "0"


def enabled() -> bool:
    return RenderSettings().hypit_render_enabled == "1"


class RenderStart(Input):
    request_key: UUID
    script_version_id: UUID
    confirmed: Approval


class RenderView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    project_id: UUID
    storyboard_id: UUID
    script_version_id: UUID
    actor_id: UUID
    request_key: UUID
    status: Literal["queued", "running", "waiting_review", "failed"]
    error: str | None
    duration_ms: int
    frame_count: int
    output_version_id: UUID | None
    mp4_sha256: str | None = None
    mp4_size: int | None = None
    elapsed_ms: int | None
    created_at: Timestamp
    finished_at: Timestamp | None


class RenderPage(BaseModel):
    enabled: bool
    runs: list[RenderView]


def _view(row: RenderRun) -> RenderView:
    view = RenderView.model_validate(row)
    if row.artifacts:
        mp4 = row.artifacts["video"]
        view.mp4_sha256, view.mp4_size = mp4["sha256"], mp4["size"]
    return view


def _parent(db: Session, run_id: UUID, *, lock: bool = False) -> StoryboardRun:
    run = db.get(StoryboardRun, run_id, with_for_update=lock)
    if not run:
        raise HTTPException(404, "分镜不可访问。")
    return run


def _snapshot(db: Session, parent: StoryboardRun, version: UUID) -> dict:
    fixed = storyboard.locked_version(db, parent, version)
    sources = {}
    for shot in fixed.shots:
        key = shot["asset_version_id"]
        if key not in sources:
            _, clip = assets.preview_version(db, UUID(key))
            sources[key] = {"sha256": clip.sha256, "bytes": clip.size_bytes}
    return {
        "spec": "hypit-silent@1",
        "analysis_id": str(parent.analysis_id),
        "shots": fixed.shots,
        "sources": sources,
    }


@router.get(PATH)
def history(
    run_id: UUID,
    db: DB,
    account: Account,
    response: Response,
    offset: research.Offset = 0,
    limit: research.Limit = 10,
) -> RenderPage:
    parent = _parent(db, run_id)
    membership(parent.project_id, db, account)
    rows = (
        select(RenderRun)
        .where(RenderRun.storyboard_id == run_id, RenderRun.project_id == parent.project_id)
        .order_by(RenderRun.created_at.desc(), RenderRun.id.desc())
        .offset(offset)
        .limit(limit)
    )
    response.headers.update(PRIVATE)
    return RenderPage(enabled=enabled(), runs=[_view(row) for row in db.scalars(rows)])


def enqueue(render_id: UUID) -> None:
    from app.workers.tasks import render_storyboard

    try:
        render_storyboard.apply_async(args=[str(render_id)], queue="hypit_render", retry=False)
    except Exception:
        logger.warning("Render %s remains queued. Check broker availability.", render_id)


@router.post(PATH, status_code=202)
def start(
    run_id: UUID, data: RenderStart, background: BackgroundTasks, db: DB, account: Account
) -> RenderView:
    parent = _parent(db, run_id, lock=True)
    member = membership(parent.project_id, db, account)
    require_editor(member)
    if not data.confirmed:
        raise HTTPException(422, "请确认生成静音字幕审核片。")
    rows = select(RenderRun).where(RenderRun.storyboard_id == run_id)
    prior = db.scalar(rows.where(RenderRun.request_key == data.request_key))
    if prior:
        if prior.actor_id != member.user_id or prior.script_version_id != data.script_version_id:
            raise HTTPException(409, "请求编号已用于其他制作请求。")
        return _view(prior)
    if not enabled():
        raise HTTPException(503, "本地 Hypit 渲染尚未启用。")
    if db.scalar(rows.where(RenderRun.status.in_(("queued", "running")))):
        raise HTTPException(409, "该分镜已有制作任务。请刷新查看。")
    snapshot = _snapshot(db, parent, data.script_version_id)
    paid.lock_editor(db, member.project_id, member.user_id)
    duration = sum(s["duration_ms"] for s in snapshot["shots"])
    job = RenderRun(
        id=uuid4(),
        project_id=parent.project_id,
        storyboard_id=run_id,
        script_version_id=data.script_version_id,
        actor_id=member.user_id,
        request_key=data.request_key,
        status="queued",
        inputs=snapshot,
        duration_ms=duration,
        frame_count=(duration * 30 + 500) // 1000,
    )
    db.add(job)
    log_event(
        db,
        member,
        "render.queued",
        job.id,
        script_version_id=str(job.script_version_id),
        spec=snapshot["spec"],
        provider_requests=0,
    )
    db.flush()
    background.add_task(enqueue, job.id)
    return _view(job)


def _actor(job: RenderRun) -> Member:
    return Member(project_id=job.project_id, user_id=job.actor_id)


def _lock(db: Session, key: UUID, status: str) -> RenderRun | None:
    return db.scalar(
        select(RenderRun)
        .where(RenderRun.id == key, RenderRun.status == status)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _fail(db: Session, job: RenderRun, reason: str) -> None:
    job.status, job.finished_at, job.error = "failed", now(), reason
    log_event(db, _actor(job), "render.failed", job.id, reason=reason)


def _age(stamp: datetime) -> timedelta:
    return now() - (stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC))


def _verify(db: Session, job: RenderRun) -> None:
    if not enabled():
        raise HTTPException(503, "本地渲染已关闭。")
    paid.lock_editor(db, job.project_id, job.actor_id)
    parent = _parent(db, job.storyboard_id)
    if parent.project_id != job.project_id or (
        _snapshot(db, parent, job.script_version_id) != job.inputs
    ):
        raise HTTPException(409, "分镜或素材已发生变化。")


def _key(project: UUID, output: UUID, kind: str) -> str:
    return f"projects/{project}/deliveries/{output}/{FILES[kind][0]}"


def _archive(store: StorageAdapter, folder: Path, project: UUID, output: UUID, frames: int) -> dict:
    checks = json.loads((folder / "delivery.json").read_text())
    if checks["provider_requests"] != 0 or checks["frame_count"] != frames:
        raise ValueError("Unexpected delivery")
    result = {"local_requests": checks["local_requests"], "provider_requests": 0}
    for kind, (name, limit) in FILES.items():
        path = folder / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError("Invalid render output")
        key = _key(project, output, kind)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            store.put(key, stream)
        with store.open(key) as stream:
            if hashlib.file_digest(stream, "sha256").hexdigest() != digest:
                raise ValueError("Delivery verification failed")
        result[kind] = {"sha256": digest, "size": path.stat().st_size}
    return result


def execute(db: Session, store: StorageAdapter, render_id: UUID) -> None:
    """Claim once, release DB locks during CLI work and publish all outputs together."""
    job = _lock(db, render_id, "queued")
    if not job:
        return
    try:
        if _age(job.created_at) >= QUEUE_TTL:
            raise HTTPException(409, "制作任务已过期。")
        _verify(db, job)
        sources = {}
        for vid in job.inputs["sources"]:
            clip = db.get_one(AssetVersion, UUID(vid))
            db.expunge(clip)
            sources[vid] = clip
    except (HTTPException, ValueError) as exc:
        _fail(db, job, exc.detail if isinstance(exc, HTTPException) else "素材记录异常。")
        db.commit()
        return

    project, shots, frames = job.project_id, job.inputs["shots"], job.frame_count
    job.status, job.started_at = "running", now()
    log_event(db, _actor(job), "render.started", job.id)
    db.commit()
    start_time = monotonic()
    output = uuid4()
    reason = "素材读取或完整性校验失败。"
    try:
        with TemporaryDirectory(prefix="vw-") as tmp:
            paths = {}
            for i, (vid, clip) in enumerate(sources.items()):
                path = Path(tmp) / f"source-{i}.mp4"
                path.write_bytes(assets.read_original(store, clip))
                paths[vid] = path
            reason = "本地编译或渲染失败。请检查 Hypit、Chrome、字体和媒体工具。"
            folder = Path(tmp) / "edit"
            folder.mkdir()
            hypit.render(folder, shots, paths)
            reason = "成片校验或存储失败。请检查存储空间和导出规格。"
            artifacts = _archive(store, folder, project, output, frames)
        elapsed = round((monotonic() - start_time) * 1000)
        reason = "任务已失效或项目权限已变更。"
        job = _lock(db, render_id, "running")
        if not job or _age(job.started_at) >= RUN_TTL:
            raise ValueError("Attempt expired")
        _verify(db, job)
        job.artifacts, job.output_version_id, job.elapsed_ms = artifacts, output, elapsed
        job.status, job.finished_at = "waiting_review", now()
        log_event(
            db,
            _actor(job),
            "render.waiting_review",
            render_id,
            output_version_id=str(output),
            elapsed_ms=elapsed,
            provider_requests=0,
            local_requests=artifacts["local_requests"],
        )
        db.commit()
    except Exception as exc:
        # Never log provider output, private paths or user-supplied captions.
        if isinstance(exc, hypit.InvalidVideoSpan):
            reason = "去声后画面时长不足或无法核实。请逐镜检查素材并调整后重新锁稿。"
        logger.warning("Render %s failed (%s)", render_id, type(exc).__name__)
        db.rollback()
        job = db.get(RenderRun, render_id, with_for_update=True, populate_existing=True)
        if job and job.output_version_id == output:
            return  # An ambiguous commit succeeded. Never delete the published version.
        if job and job.status == "running":
            _fail(db, job, reason)
        db.commit()
        for kind in FILES:
            try:
                store.delete(_key(project, output, kind))
            except (OSError, ValueError):
                logger.warning("Check incomplete artifact for render %s", render_id)


def recover(db: Session) -> list[UUID]:
    """Only redispatch jobs which have never been claimed."""
    candidates = db.execute(
        select(RenderRun.id, RenderRun.status).where(
            ((RenderRun.status == "queued") & (RenderRun.created_at < now() - timedelta(minutes=1)))
            | ((RenderRun.status == "running") & (RenderRun.started_at < now() - RUN_TTL))
        )
    ).all()
    pending = []
    for rid, status in candidates:
        row = _lock(db, rid, status)
        if not row:
            continue
        if status == "running":
            _fail(db, row, "超时未收到成片。请先核实渲染进程。")
        elif _age(row.created_at) >= QUEUE_TTL:
            _fail(db, row, "排队超时。请确认专用渲染 Worker 正在运行。")
        else:
            pending.append(rid)
    db.commit()
    return pending


def _artifact(db: Session, account: Account, rid: UUID, kind: str) -> tuple[str, dict]:
    row = db.get(RenderRun, rid)
    if not row:
        raise HTTPException(404, "制作任务不可访问。")
    member = membership(row.project_id, db, account)
    if kind != "video":
        require_editor(member)
    if row.status != "waiting_review" or not row.artifacts or not row.output_version_id:
        raise HTTPException(409, "成片尚未就绪。")
    return _key(row.project_id, row.output_version_id, kind), row.artifacts[kind]


def _read(store: StorageAdapter, key: str, meta: dict, kind: str) -> bytes:
    try:
        if 0 < meta["size"] <= FILES[kind][1]:
            with store.open(key) as stream:
                data = stream.read(meta["size"] + 1)
            if len(data) == meta["size"] and hashlib.sha256(data).hexdigest() == meta["sha256"]:
                return data
    except (OSError, ValueError):
        pass
    raise HTTPException(409, "产物不完整或不可读。")


def _binary(media_type: str) -> dict:
    return {"content": {media_type: {"schema": {"type": "string", "format": "binary"}}}}


@router.get(
    "/renders/{rid}/video",
    response_class=Response,
    responses={
        200: _binary("video/mp4"),
        206: _binary("video/mp4"),
        416: {"description": "Invalid range"},
    },
)
def video(rid: UUID, db: DB, account: Account, store: assets.Store, request: Request) -> Response:
    key, meta = _artifact(db, account, rid, "video")
    return media_response(request, _read(store, key, meta, "video"), "video/mp4")


@router.get(
    "/renders/{rid}/svml",
    response_class=Response,
    responses={200: _binary("application/octet-stream")},
)
def svml(rid: UUID, db: DB, account: Account, store: assets.Store) -> Response:
    key, meta = _artifact(db, account, rid, "svml")
    return Response(
        _read(store, key, meta, "svml"),
        media_type="application/octet-stream",
        headers={**PRIVATE, "Content-Disposition": 'attachment; filename="main.svml"'},
    )


@router.get(
    "/renders/{rid}/project",
    response_class=StreamingResponse,
    responses={200: _binary("application/zip")},
)
def bundle(rid: UUID, db: DB, account: Account, store: assets.Store) -> StreamingResponse:
    key, meta = _artifact(db, account, rid, "project")
    # Project packs can contain multiple source files. Verify and stream the same handle.
    stream = None
    try:
        stream = store.open(key)
        if not 0 < meta["size"] <= FILES["project"][1] or (
            hashlib.file_digest(stream, "sha256").hexdigest() != meta["sha256"]
        ):
            raise ValueError
        stream.seek(0)
    except (OSError, ValueError):
        if stream:
            stream.close()
        raise HTTPException(409, "工程包不完整或不可读。") from None

    def chunks():
        with stream:
            while chunk := stream.read(256 * 1024):
                yield chunk

    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={
            **PRIVATE,
            "Content-Length": str(meta["size"]),
            "Content-Disposition": 'attachment; filename="hypit-project.zip"',
        },
    )
