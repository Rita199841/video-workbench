"""Local-only review production. Never expose source paths or accept client-authored SVML."""

import hashlib
import json
import logging
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import BinaryIO, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, research
from app.auth import DB, Account, log_event, membership, require_editor
from app.core.config import PROJECT_ROOT, get_settings
from app.harness import edit_plan, paid, render_audio, storyboard
from app.harness.analysis_schema import Approval, Input, Timestamp
from app.harness.story_schema import Plan
from app.integrations import hypit
from app.integrations.storage import StorageAdapter
from app.media_response import PRIVATE, checked_copy, media_response
from app.models import AssetVersion, Member, RenderEdit, RenderReview, RenderRun, StoryboardRun, now

router = APIRouter(tags=["hypit-render"])
PATH = "/storyboards/{run_id}/renders"
QUEUE_TTL = timedelta(minutes=15)
RUN_TTL = timedelta(minutes=30)
FILES = {
    "video": ("final.mp4", None),
    "svml": ("main.svml", 1024**2),
    "project": ("project.zip", None),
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
    soundtrack: render_audio.Soundtrack | None = None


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
    audio_mode: Literal["silent", "voiced"] = "silent"
    word_count: int = 0
    frame_count: int
    output_version_id: UUID | None
    parent_render_id: UUID | None
    root_delivery_task_id: UUID
    delivery_version: int
    review_status: Literal["waiting_review", "approved", "changes_requested"] | None = None
    selected_output_version_id: UUID | None
    mp4_sha256: str | None = None
    mp4_size: int | None = None
    elapsed_ms: int | None
    created_at: Timestamp
    finished_at: Timestamp | None


class RenderPage(BaseModel):
    enabled: bool
    runs: list[RenderView]


def view(db: Session, row: RenderRun) -> RenderView:
    view = RenderView.model_validate(row)
    if track := row.inputs.get("soundtrack"):
        view.audio_mode = "voiced"
        view.word_count = len(track["words"])
    root = db.get_one(RenderRun, row.root_delivery_task_id)
    view.selected_output_version_id = root.selected_output_version_id
    if row.artifacts:
        view.review_status = row.review_decision or "waiting_review"
        mp4 = row.artifacts["video"]
        view.mp4_sha256, view.mp4_size = mp4["sha256"], mp4["size"]
    return view


def _parent(db: Session, run_id: UUID, *, lock: bool = False) -> StoryboardRun:
    run = db.get(StoryboardRun, run_id, with_for_update=lock)
    if not run:
        raise HTTPException(404, "分镜不可访问。")
    return run


def _snapshot(
    db: Session,
    parent: StoryboardRun,
    version: UUID,
    base: RenderRun | None = None,
    patch: dict | None = None,
    soundtrack: dict | None = None,
    draft: RenderEdit | None = None,
) -> dict:
    fixed = storyboard.locked_version(db, parent, version)
    shots = fixed.shots
    styles, pictures = {}, {}
    if base:
        if (
            not patch
            or base.storyboard_id != parent.id
            or base.project_id != parent.project_id
            or base.script_version_id != version
            or base.review_decision != "changes_requested"
            or patch["output_version_id"] != str(base.output_version_id)
        ):
            raise HTTPException(409, "请从已退回的成片版本发起返修。")
        comment = db.get(RenderReview, UUID(patch["comment_id"]))
        if (
            not comment
            or comment.render_id != base.id
            or comment.action != "comment"
            or comment.output_version_id != base.output_version_id
            or not comment.shot_number
        ):
            raise HTTPException(422, "请选择当前版的时间点批注。")
        idx = comment.shot_number - 1
        shots, styles, pictures = edit_plan.resolve(db, base, patch, idx, draft)
        original, changed = base.inputs["shots"][idx], shots[idx]
        if soundtrack and original["subtitle"] != changed["subtitle"]:
            # A voiced revision explicitly replaces this shot's spoken line as well.
            changed["voiceover"] = changed["subtitle"]
        shots[idx] = changed
        analysis, pool = storyboard._inputs(db, parent)
        try:
            issues = storyboard._checked(Plan(shots=shots), parent.brief, analysis, pool)
        except ValueError as exc:
            raise HTTPException(422, "请核对本次锁稿的授权素材及镜头内容。") from exc
        if issues:
            raise HTTPException(422, issues[0])
    sources = {}
    for shot in shots:
        key = shot["asset_version_id"]
        if key not in sources:
            _, clip = assets.preview_version(db, UUID(key))
            sources[key] = {"sha256": clip.sha256, "bytes": clip.size_bytes}
    for index, receipt in pictures.items():
        if sources[shots[int(index)]["asset_version_id"]]["sha256"] != receipt["source_sha256"]:
            raise HTTPException(409, "样片对应的原片已变化。")
    if base:
        edit_plan.check_change(base, idx, shots, sources, styles, patch, draft)
    return {
        "spec": "hypit-voiced@1" if soundtrack else "hypit-silent@1",
        **({"soundtrack": soundtrack} if soundtrack else {}),
        "analysis_id": str(parent.analysis_id),
        "shots": shots,
        **({"styles": styles} if styles else {}),
        **({"pictures": pictures} if pictures else {}),
        **(
            {"patch": patch, "parent_svml_sha256": base.artifacts["svml"]["sha256"]} if base else {}
        ),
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
    return RenderPage(enabled=enabled(), runs=[view(db, row) for row in db.scalars(rows)])


def enqueue(render_id: UUID) -> None:
    from app.workers.tasks import render_storyboard

    try:
        render_storyboard.apply_async(args=[str(render_id)], retry=False)
    except Exception:
        logger.warning("Render %s remains queued. Check broker availability.", render_id)


@router.post(PATH, status_code=202)
def start(
    run_id: UUID,
    data: RenderStart,
    background: BackgroundTasks,
    db: DB,
    account: Account,
    store: assets.Store,
) -> RenderView:
    parent = _parent(db, run_id, lock=True)
    member = membership(parent.project_id, db, account)
    return submit(db, member, parent, data, background, store)


def submit(
    db: Session,
    member: Member,
    parent: StoryboardRun,
    data: RenderStart,
    background: BackgroundTasks,
    store: StorageAdapter,
    base: RenderRun | None = None,
    patch: dict | None = None,
) -> RenderView:
    run_id = parent.id
    require_editor(member)
    if not data.confirmed:
        raise HTTPException(422, "请确认生成审核片。")
    audio = data.soundtrack.model_dump(mode="json") if data.soundtrack else None
    if base and base.inputs.get("soundtrack") and not audio:
        raise HTTPException(422, "有声成片返修需重新确认配音、商用音乐和逐词时间码。")
    rows = select(RenderRun).where(RenderRun.storyboard_id == run_id)
    prior = db.scalar(rows.where(RenderRun.request_key == data.request_key))
    if prior:
        if (
            prior.actor_id != member.user_id
            or prior.script_version_id != data.script_version_id
            or prior.parent_render_id != (base.id if base else None)
            or prior.inputs.get("patch") != patch
            or prior.inputs.get("soundtrack") != audio
        ):
            raise HTTPException(409, "请求编号已用于其他制作请求。")
        return view(db, prior)
    if not enabled():
        raise HTTPException(503, "本地 Hypit 渲染尚未启用。")
    if db.scalar(rows.where(RenderRun.status.in_(("queued", "running")))):
        raise HTTPException(409, "该分镜已有制作任务。请刷新查看。")
    if base and child(db, base.id):
        raise HTTPException(409, "此版本已有返修任务。")
    snapshot = _snapshot(db, parent, data.script_version_id, base, patch, audio)
    if data.soundtrack:
        render_audio.preflight(
            store,
            member.project_id,
            data.script_version_id,
            member.user_id,
            data.soundtrack,
            snapshot["shots"],
            base,
        )
    paid.lock_editor(db, member.project_id, member.user_id)
    duration = sum(s["duration_ms"] for s in snapshot["shots"])
    key = uuid4()
    job = RenderRun(
        id=key,
        root_delivery_task_id=base.root_delivery_task_id if base else key,
        parent_render_id=base.id if base else None,
        delivery_version=base.delivery_version + 1 if base else 1,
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
        word_count=len(data.soundtrack.words) if data.soundtrack else 0,
        root_delivery_task_id=str(job.root_delivery_task_id),
        parent_render_id=str(base.id) if base else None,
        comment_id=patch["comment_id"] if patch else None,
        provider_requests=0,
    )
    if patch and patch.get("edit_id"):
        log_event(
            db,
            member,
            "render.edit_confirmed",
            UUID(patch["edit_id"]),
            request_key=str(data.request_key),
            sample_sha256=patch["sample_sha256"],
            child_render_id=str(job.id),
        )
    db.flush()
    background.add_task(enqueue, job.id)
    return view(db, job)


def child(db: Session, rid: UUID) -> UUID | None:
    return db.scalar(
        select(RenderRun.id).where(RenderRun.parent_render_id == rid, RenderRun.status != "failed")
    )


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
    base = db.get(RenderRun, job.parent_render_id) if job.parent_render_id else None
    if (
        parent.project_id != job.project_id
        or (
            job.parent_render_id
            and (
                not base
                or base.root_delivery_task_id != job.root_delivery_task_id
                or base.delivery_version + 1 != job.delivery_version
            )
        )
        or _snapshot(
            db,
            parent,
            job.script_version_id,
            base,
            job.inputs.get("patch"),
            job.inputs.get("soundtrack"),
        )
        != job.inputs
    ):
        raise HTTPException(409, "分镜或素材已发生变化。")


def _key(project: UUID, output: UUID, kind: str) -> str:
    return f"projects/{project}/deliveries/{output}/{FILES[kind][0]}"


def _limit(kind: str) -> int:
    if kind == "video":
        return get_settings().output_bytes
    if kind == "project":
        # The editable package contains up to 24 source clips and ancillary files.
        return 24 * get_settings().upload_bytes + 64 * 1024**2
    return FILES[kind][1]


def _archive(
    store: StorageAdapter, folder: Path, project: UUID, output: UUID, frames: int, word_count: int
) -> dict:
    checks = json.loads((folder / "delivery.json").read_text())
    if checks["provider_requests"] != 0 or checks["frame_count"] != frames:
        raise ValueError("Unexpected delivery")
    if word_count and (
        checks.get("spec") != "hypit-voiced@1" or checks.get("word_count") != word_count
    ):
        raise ValueError("Missing voiced render receipt")
    result = {"local_requests": checks["local_requests"], "provider_requests": 0}
    for kind, (name, _) in FILES.items():
        limit = _limit(kind)
        path = folder / name
        if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= limit:
            raise ValueError("Invalid render output")
        key = _key(project, output, kind)
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
            stream.seek(0)
            store.put(key, stream)
        size = path.stat().st_size
        checked_copy(store, key, size, digest)
        result[kind] = {"sha256": digest, "size": size}
    return result


def _carry_open_issues(db: Session, job: RenderRun) -> None:
    """Keep every other blocking note visible. Decisions never carry over."""
    target = UUID(job.inputs["patch"]["comment_id"])
    unresolved = select(RenderReview).where(
        RenderReview.render_id == job.parent_render_id,
        RenderReview.action == "comment",
        RenderReview.id != target,
        RenderReview.severity.in_(("change", "blocker")),
    )
    previous = db.get_one(RenderRun, job.parent_render_id)

    def edges(row):
        elapsed = 0
        result = [0]
        for shot in row.inputs["shots"]:
            elapsed += shot["duration_ms"]
            result.append(((elapsed * 30 + 500) // 1000 * 1000 + 29) // 30)
        return result

    before, after = edges(previous), edges(job)

    def shift(note):
        i = note.shot_number - 1
        return min(after[i + 1] - 1, after[i] + note.at_ms - before[i])

    for note in db.scalars(unresolved):
        db.add(
            RenderReview(
                render_id=job.id,
                output_version_id=job.output_version_id,
                actor_id=note.actor_id,
                carried_from_id=note.id,
                request_key=uuid4(),
                action="comment",
                message=note.message,
                at_ms=shift(note),
                shot_number=note.shot_number,
                severity=note.severity,
            )
        )


def execute(db: Session, store: StorageAdapter, render_id: UUID) -> None:
    """Claim once, release DB locks during CLI work and publish all outputs together."""
    job = _lock(db, render_id, "queued")
    if not job:
        return
    try:
        if _age(job.created_at) >= QUEUE_TTL:
            raise HTTPException(409, "制作任务已过期。")
        _verify(db, job)
        if job.parent_render_id:
            base = db.get_one(RenderRun, job.parent_render_id)
            _read(
                store,
                _key(base.project_id, base.output_version_id, "svml"),
                base.artifacts["svml"],
                "svml",
            )
        sources = {}
        for vid in job.inputs["sources"]:
            clip = db.get_one(AssetVersion, UUID(vid))
            db.expunge(clip)
            sources[vid] = clip
    except (HTTPException, ValueError) as exc:
        _fail(db, job, exc.detail if isinstance(exc, HTTPException) else "素材记录异常。")
        db.commit()
        return

    project, shots, frames = job.project_id, [dict(s) for s in job.inputs["shots"]], job.frame_count
    for key, style in job.inputs.get("styles", {}).items():
        shots[int(key)]["caption_style"] = style
    pictures = job.inputs.get("pictures", {})
    script_version_id, actor_id = job.script_version_id, job.actor_id
    audio = job.inputs.get("soundtrack")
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
                with path.open("wb") as dest:
                    assets.copy_original(store, clip, dest)
                paths[vid] = path
            for key, receipt in pictures.items():
                eid = UUID(receipt["id"])
                path = Path(tmp) / f"picture-{eid}.mp4"
                with path.open("xb") as dest:
                    checked_copy(
                        store,
                        edit_plan.sample_key(project, eid),
                        receipt["size"],
                        receipt["sha256"],
                        dest,
                    )
                paths[str(eid)] = path
                shots[int(key)].update(picture_id=str(eid), picture_sha256=receipt["sha256"])
            reason = "本地编译或渲染失败。请检查 Hypit、Chrome、字体和媒体工具。"
            folder = Path(tmp) / "edit"
            folder.mkdir()
            if audio:
                reason = "音轨读取或校验失败。请重新上传授权音频。"
                soundtrack = render_audio.local_copy(
                    Path(tmp),
                    store,
                    project,
                    script_version_id,
                    actor_id,
                    render_audio.Soundtrack.model_validate(audio),
                )
                reason = "有声渲染失败。请检查配音、音乐、逐词字幕和本地 Hypit 环境。"
                hypit.render(folder, shots, paths, soundtrack=soundtrack)
            else:
                hypit.render(folder, shots, paths)
            reason = "成片校验或存储失败。请检查存储空间和导出规格。"
            artifacts = _archive(
                store,
                folder,
                project,
                output,
                frames,
                len(audio["words"]) if audio else 0,
            )
        elapsed = round((monotonic() - start_time) * 1000)
        reason = "任务已失效或项目权限已变更。"
        job = _lock(db, render_id, "running")
        if not job or _age(job.started_at) >= RUN_TTL:
            raise ValueError("Attempt expired")
        _verify(db, job)
        job.artifacts, job.output_version_id, job.elapsed_ms = artifacts, output, elapsed
        job.status, job.finished_at = "waiting_review", now()
        if job.parent_render_id:
            db.flush()
            _carry_open_issues(db, job)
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


def _read(
    store: StorageAdapter, key: str, meta: dict, kind: str, target: BinaryIO | None = None
) -> None:
    try:
        if 0 < meta["size"] <= _limit(kind):
            checked_copy(store, key, meta["size"], meta["sha256"], target)
            return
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
    return media_response(request, lambda out: _read(store, key, meta, "video", out))


@router.get(
    "/renders/{rid}/svml",
    response_class=Response,
    responses={200: _binary("application/octet-stream")},
)
def svml(rid: UUID, db: DB, account: Account, store: assets.Store) -> Response:
    key, meta = _artifact(db, account, rid, "svml")
    return media_response(
        None,
        lambda out: _read(store, key, meta, "svml", out),
        "application/octet-stream",
        disposition='attachment; filename="main.svml"',
    )


@router.get(
    "/renders/{rid}/project",
    response_class=Response,
    responses={200: _binary("application/zip")},
)
def bundle(rid: UUID, db: DB, account: Account, store: assets.Store) -> Response:
    key, meta = _artifact(db, account, rid, "project")
    return media_response(
        None,
        lambda out: _read(store, key, meta, "project", out),
        "application/zip",
        disposition='attachment; filename="hypit-project.zip"',
    )
