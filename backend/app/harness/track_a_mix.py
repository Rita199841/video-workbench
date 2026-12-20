"""Confirm a project-scoped G1 plan, then render a versioned, private preview."""

import logging
from datetime import UTC, datetime, timedelta
from hashlib import file_digest, sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, BinaryIO, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response
from pydantic import BaseModel, ConfigDict, Field, StrictBool, StringConstraints, field_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.auth import DB, Account, log_event, membership, require_editor
from app.core.config import get_settings
from app.harness import paid, track_a
from app.integrations.storage import StorageAdapter
from app.integrations.track_a import mix
from app.media_response import PRIVATE, checked_copy, media_response
from app.models import (
    Asset,
    AssetVersion,
    DailyAutomationBatch,
    Member,
    ResearchItem,
    TrackAMix,
    TrackARun,
    now,
)
from app.research import Offset, StrictInput, accessible_item

router = APIRouter(prefix="/track-a", tags=["track-a"])
logger = logging.getLogger(__name__)
PENDING = ("queued", "running")
QUEUE_TTL = timedelta(minutes=15)
RUN_TTL = timedelta(minutes=17)
PAGE_SIZE = 10


class Pick(StrictInput):
    slot: int = Field(strict=True, ge=1, le=60)
    asset_version_id: UUID
    start_ms: int = Field(strict=True, ge=0)


class MixRequest(StrictInput):
    request_key: UUID
    previous_mix_id: UUID | None
    shots: list[Pick] = Field(min_length=1, max_length=60)
    audio_version_id: UUID | None
    audio_rights: (
        Annotated[
            str,
            StringConstraints(
                strip_whitespace=True, min_length=1, max_length=300, pattern=r"^[^\x00]*$"
            ),
        ]
        | None
    )
    confirmed: StrictBool


class SegmentOptions(BaseModel):
    slot: int
    frames: int
    category_code: str
    candidates: list[UUID]


class LockedShot(Pick):
    frames: int
    category_code: str


class MixView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    run_id: UUID
    project_id: UUID
    version: int
    review_decision: Literal["approved", "changes_requested"] | None
    parent_mix_id: UUID | None
    generated_bed: bool = False
    product_code: str | None = None
    synthesis_mode: str | None = None
    voice_source: str | None = None
    status: Literal["queued", "running", "waiting_review", "failed"]
    error: str | None
    created_at: datetime
    shots: list[LockedShot]
    audio_version_id: UUID | None
    audio_rights: str | None
    frame_count: int
    actual_frames: list[int]
    output_version_id: UUID | None
    mp4_size: int | None
    mp4_sha256: str | None

    @field_validator("created_at")
    @classmethod
    def utc(cls, value: datetime) -> datetime:
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


class MixSelection(BaseModel):
    selected_output_version_id: UUID | None
    selected_version: int | None


class MixPage(MixSelection):
    segments: list[SegmentOptions]
    items: list[MixView]
    has_more: bool
    latest_id: UUID | None
    can_start: bool
    blocked_reason: str | None


def _source(db: Session, account: Account, run_id: UUID, *, edit: bool = False):
    run = db.get(TrackARun, run_id)
    if not run:
        raise HTTPException(404, "找不到此预检。")
    item, member = accessible_item(db, account, run.item_id)
    if edit:
        require_editor(member)
        db.refresh(item, with_for_update=True)
        db.refresh(run)
    if run.route != "A" or run.code != 0:
        raise HTTPException(409, "请完成预检并选择 A 线。")
    return run, item, member


def _minimum(segment: dict, frames: int) -> int:
    # Quantization may add a fraction of a frame. Respect both the preflight and 0.75x.
    return max(segment["need_ms"], (frames * 750 + mix.FPS - 1) // mix.FPS)


def _plan(db: Session, item: ResearchItem, run: TrackARun, *, allow_unrouted=False):
    eligible = run.route == "A" or (allow_unrouted and run.route is None)
    if run.item_id != item.id or not eligible or run.code != 0:
        raise HTTPException(409, "产线或预检状态已改变。")
    clips = track_a.checked_stock(db, item, run)
    categories = {UUID(s["asset_version_id"]): s["category_code"] for s in run.inventory}
    policy = run.mix_policy or {}
    if policy:
        current = {
            str(vid): [product, category]
            for vid, product, category in db.execute(
                select(AssetVersion.id, Asset.product_code, Asset.category_code)
                .join(Asset)
                .where(AssetVersion.id.in_(clips))
            )
        }
        if current != policy["stock"]:
            raise HTTPException(409, "产品或分类已更改。请重新预检。")
    used = set()
    segments = []
    previous = 0
    if run.segments[-1]["end_ms"] > 300_000:
        raise HTTPException(422, "本地预览支持最长 5 分钟的参考片。")
    for line in run.segments:
        # Round cumulative boundaries once so individual rounding errors cannot add up.
        end = (line["end_ms"] * mix.FPS + 500) // 1000
        frames = end - previous
        previous = end
        if frames < 1:
            raise HTTPException(422, f"第 {line['slot']} 段不足一帧。请合并后再预检。")
        category = line["substitute"] or line["category_code"]
        need = _minimum(line, frames)
        candidates = [
            k for k, clip in clips.items() if categories[k] == category and clip.duration_ms >= need
        ]
        if policy:
            eligible_ids = policy["choices"][len(segments)]
            candidates = [UUID(vid) for vid in eligible_ids if UUID(vid) in candidates]
        if not candidates:
            raise HTTPException(409, f"第 {line['slot']} 段需要 {need} 毫秒可用画面。请补料重检。")
        # v0.4 prefers unused assets. Break ties deterministically for reproducible previews.
        if not policy:
            candidates.sort(key=lambda key: (key in used, str(key)))
        used.add(candidates[0])
        segments.append(
            SegmentOptions(
                slot=line["slot"], frames=frames, category_code=category, candidates=candidates
            )
        )
    return segments, clips


def _lock_shots(
    run: TrackARun,
    options: list[SegmentOptions],
    clips: dict[UUID, AssetVersion],
    picks: list[Pick],
    audio_id: UUID | None,
    rights: str | None,
) -> list[dict]:
    if len(picks) != len(options):
        raise HTTPException(422, "请逐段配片。每段选择一个画面。")
    if len(
        {clips[p.asset_version_id].asset_id for p in picks if p.asset_version_id in clips}
    ) != len(picks):
        raise HTTPException(422, "每段必须选择不同的可剪辑原素材。")
    locked = []
    for pick, segment, line in zip(picks, options, run.segments, strict=True):
        if pick.slot != segment.slot or pick.asset_version_id not in segment.candidates:
            raise HTTPException(422, f"第 {segment.slot} 段的顺序、分类或素材版本不匹配。")
        available = clips[pick.asset_version_id].duration_ms - pick.start_ms
        if available < _minimum(line, segment.frames):
            raise HTTPException(422, f"第 {segment.slot} 段入点后时长不足。请提前入点或换片。")
        locked.append(
            {
                **pick.model_dump(mode="json"),
                "frames": segment.frames,
                "category_code": segment.category_code,
            }
        )
    if (audio_id is None) != (rights is None):
        raise HTTPException(422, "使用原声需要同时提供授权音源和使用依据。")
    if audio_id is not None and (
        audio_id not in clips
        or clips[audio_id].duration_ms * mix.FPS < 1000 * sum(x.frames for x in options)
    ):
        raise HTTPException(422, "请选择本次预检内时长覆盖全片的授权音源。")
    return locked


def selected(db: Session, run_id: UUID) -> TrackAMix | None:
    return db.scalar(select(TrackAMix).filter_by(run_id=run_id, selected=True))


def child(db: Session, mix_id: UUID) -> UUID | None:
    return db.scalar(
        select(TrackAMix.id).where(TrackAMix.parent_mix_id == mix_id, TrackAMix.status != "failed")
    )


def _versions(run_id: UUID):
    return select(TrackAMix).where(TrackAMix.run_id == run_id).order_by(TrackAMix.version.desc())


@router.get("/{run_id}/mixes")
def page(run_id: UUID, db: DB, account: Account, response: Response, offset: Offset = 0) -> MixPage:
    run, item, member = _source(db, account, run_id)
    rows = _versions(run_id)
    latest = db.scalar(rows.limit(1))
    versions = db.scalars(rows.offset(offset).limit(PAGE_SIZE + 1)).all()
    reason = None
    try:
        options, _ = _plan(db, item, run)
    except HTTPException as exc:
        # History is still available if the input inventory can no longer be used.
        options, reason = [], str(exc.detail)
    if track_a.latest_preflight(db, item.id) != run:
        reason = "已有更新的预检。请重新打开最新结果。"
    elif latest and latest.status in PENDING:
        reason = "此预检已有混剪任务正在处理。"
    response.headers.update(PRIVATE)
    chosen = selected(db, run_id)
    return MixPage(
        selected_output_version_id=chosen.output_version_id if chosen else None,
        selected_version=chosen.version if chosen else None,
        segments=options,
        items=[MixView.model_validate(row) for row in versions[:PAGE_SIZE]],
        has_more=len(versions) > PAGE_SIZE,
        latest_id=latest.id if latest else None,
        can_start=not reason and member.role in {"admin", "editor"},
        blocked_reason=reason,
    )


def enqueue(mix_id: UUID) -> bool:
    from app.workers.tasks import render_mix

    try:
        render_mix.apply_async(args=[str(mix_id)], retry=False)
        return True
    except Exception:
        logger.warning("Mix %s dispatch failed. Check broker availability.", mix_id)
        return False


@router.post("/{run_id}/mixes", status_code=202)
def start(
    run_id: UUID, data: MixRequest, background: BackgroundTasks, db: DB, account: Account
) -> MixView:
    run, item, member = _source(db, account, run_id, edit=True)
    return submit(db, run, item, member, data, background)


def submit(
    db: Session,
    run: TrackARun,
    item: ResearchItem,
    member: Member,
    data: MixRequest,
    background: BackgroundTasks | None,
    parent_mix_id: UUID | None = None,
    *,
    daily_batch_id: UUID | None = None,
    combo_fingerprint: str | None = None,
    batch_request: UUID | None = None,
    voice_source: str | None = None,
) -> MixView:
    """Both callers hold the same reference lock before checking the version and enqueueing."""
    run_id = run.id
    automatic = daily_batch_id is not None
    if (automatic or batch_request is not None) != bool(combo_fingerprint) or (
        not automatic and batch_request is None and background is None
    ):
        raise ValueError("混剪调度参数不完整。")
    if not automatic and not data.confirmed:
        raise HTTPException(422, "请先确认逐段配片、商品与音频用途。")
    rows = _versions(run_id)
    fingerprint = sha256(data.model_dump_json().encode()).hexdigest()
    prior = db.scalar(rows.where(TrackAMix.request_key == data.request_key))
    if prior:
        if (
            prior.actor_id != member.user_id
            or prior.input_hash != fingerprint
            or prior.parent_mix_id != parent_mix_id
        ):
            raise HTTPException(409, "该请求编号已用于其他方案。")
        return MixView.model_validate(prior)
    if parent_mix_id and child(db, parent_mix_id):
        raise HTTPException(409, "此版本已有返修任务。请查看返修结果。")
    latest = db.scalar(rows.limit(1))
    if track_a.latest_preflight(db, item.id) != run:
        raise HTTPException(409, "请从最新预检提交配片。")
    # A daily batch may deliberately render several distinct versions of one template.
    if (
        latest
        and latest.status in PENDING
        and not (automatic and latest.daily_batch_id == daily_batch_id)
        and batch_request is None
    ):
        raise HTTPException(409, "已有混剪在排队或处理中。")
    if data.previous_mix_id != (latest.id if latest else None):
        raise HTTPException(409, "已有新版配片。请刷新后核对。")
    options, clips = _plan(db, item, run)
    shots = _lock_shots(run, options, clips, data.shots, data.audio_version_id, data.audio_rights)
    paid.lock_editor(db, item.project_id, member.user_id)
    policy = run.mix_policy or {}
    row = TrackAMix(
        synthesis_mode=policy.get("synthesis_mode", "voiceover_first"),
        product_code=policy.get("product_code", "common"),
        voice_source=voice_source or ("own_audio" if data.audio_version_id else "muted"),
        run_id=run.id,
        parent_mix_id=parent_mix_id,
        daily_batch_id=daily_batch_id,
        combo_fingerprint=combo_fingerprint,
        project_id=item.project_id,
        actor_id=member.user_id,
        version=latest.version + 1 if latest else 1,
        status="queued",
        request_key=data.request_key,
        input_hash=fingerprint,
        shots=shots,
        audio_version_id=data.audio_version_id,
        audio_rights=data.audio_rights,
        frame_count=sum(s.frames for s in options),
    )
    db.add(row)
    db.flush()
    log_event(
        db,
        member,
        "track_a.daily_queued" if automatic else "track_a.mix_confirmed",
        row.id,
        request_key=str(row.request_key),
        run_id=str(run.id),
        version=row.version,
        parent_mix_id=str(parent_mix_id) if parent_mix_id else None,
        voiced=bool(row.audio_version_id) or row.voice_source == "reference_audio",
        voice_source=row.voice_source,
        **(
            {"generated_bed": row.generated_bed, "daily_batch_id": str(daily_batch_id)}
            if automatic
            else {}
        ),
        fps=mix.FPS,
        provider_requests=0,
    )
    if background is not None:
        background.add_task(enqueue, row.id)
    return MixView.model_validate(row)


def _lock(db: Session, mix_id: UUID, status: str) -> TrackAMix | None:
    return db.scalar(
        select(TrackAMix)
        .where(TrackAMix.id == mix_id, TrackAMix.status == status)
        .with_for_update()
        .execution_options(populate_existing=True)
    )


def _actor(row: TrackAMix) -> Member:
    return Member(project_id=row.project_id, user_id=row.actor_id)


def _failure(db: Session, row: TrackAMix, reason: str) -> None:
    row.status, row.finished_at, row.error = "failed", now(), reason
    log_event(db, _actor(row), "track_a.mix_failed", row.id, reason=reason)
    if row.daily_batch_id:
        batch = db.get_one(
            DailyAutomationBatch, row.daily_batch_id, with_for_update=True, populate_existing=True
        )
        batch.status = "degraded_ready"
        batch.summary_json = {
            **batch.summary_json,
            "warnings": [
                *batch.summary_json.get("warnings", []),
                f"A 线 v{row.version} · {reason}",
            ],
        }


def _expired(stamp: datetime) -> bool:
    created = stamp if stamp.tzinfo else stamp.replace(tzinfo=UTC)
    return now() - created >= QUEUE_TTL


def _verify(db: Session, row: TrackAMix) -> dict[UUID, AssetVersion]:
    paid.lock_editor(db, row.project_id, row.actor_id)
    run = db.get_one(TrackARun, row.run_id)
    item = db.get_one(ResearchItem, run.item_id)
    if item.project_id != row.project_id:
        raise ValueError("项目不符。")
    # A newer preflight cannot change a previously submitted version's locked cut.
    options, inventory = _plan(db, item, run)
    picks = [Pick(**{k: shot[k] for k in Pick.model_fields}) for shot in row.shots]
    locked = _lock_shots(run, options, inventory, picks, row.audio_version_id, row.audio_rights)
    if locked != row.shots or sum(s.frames for s in options) != row.frame_count:
        raise ValueError("配片快照与预检不符。")
    selected = {pick.asset_version_id for pick in picks}
    if row.audio_version_id:
        selected.add(row.audio_version_id)
    if row.voice_source == "reference_audio":
        # Keep the reference outside the entire eligible picture pool.
        _, source = assets.preview_version(db, run.asset_version_id)
        if source.id in inventory or row.audio_version_id:
            raise ValueError("原声音源与画面池冲突。")
        inventory[source.id] = source
        selected.add(source.id)
    return {key: inventory[key] for key in selected}


def _key(project: UUID, output: UUID) -> str:
    return f"projects/{project}/track-a/{output}/preview.mp4"


def _render(
    folder: Path,
    store: StorageAdapter,
    clips: dict[UUID, AssetVersion],
    shots: list[dict],
    audio_id: UUID | None,
    bed_seed: int | None = None,
) -> tuple[Path, list[int]]:
    paths = {}
    for key, clip in clips.items():
        path = folder / f"{key}.mp4"
        with path.open("wb") as dest:
            assets.copy_original(store, clip, dest)
        paths[key] = path
    cuts = []
    for shot in shots:
        key = UUID(shot["asset_version_id"])
        start = shot["start_ms"]
        cuts.append(mix.Shot(paths[key], start, clips[key].duration_ms - start, shot["frames"]))
    output = folder / "preview.mp4"
    if bed_seed is None:
        actual = mix.render(cuts, output, paths[audio_id] if audio_id else None)
    else:
        actual = mix.render(cuts, output, bed_seed=bed_seed)
    if actual != [shot["frames"] for shot in shots]:
        raise ValueError("逐段验帧失败。")
    if not 0 < output.stat().st_size <= get_settings().output_bytes:
        raise ValueError("成片大小异常。")
    return output, actual


def _discard(store: StorageAdapter, key: str) -> None:
    try:
        store.delete(key)
    except (OSError, ValueError):
        logger.warning("Could not discard an incomplete mix artifact")


def execute(db: Session, store: StorageAdapter, mix_id: UUID) -> None:
    """A redelivery can only claim a queued job. Never keep a DB lock while encoding."""
    row = _lock(db, mix_id, "queued")
    if not row:
        return
    if _expired(row.created_at):
        _failure(db, row, "排队超时。请检查混剪 Worker 后重新提交。")
        db.commit()
        return
    try:
        clips = _verify(db, row)
    except (ValueError, HTTPException):
        _failure(db, row, "权限、素材或预检版本已变更。请重新核对配片。")
        db.commit()
        return
    for clip in clips.values():
        db.expunge(clip)
    project, shots, audio_id = row.project_id, row.shots, row.audio_version_id
    if row.voice_source == "reference_audio":
        audio_id = db.get_one(TrackARun, row.run_id).asset_version_id
    bed_seed = row.id.int if row.generated_bed else None
    row.status, row.started_at = "running", now()
    log_event(db, _actor(row), "track_a.mix_started", mix_id)
    db.commit()

    output = uuid4()
    key = _key(project, output)
    try:
        with TemporaryDirectory(prefix="track-a-") as tmp:
            path, frames = _render(Path(tmp), store, clips, shots, audio_id, bed_seed)
            size = path.stat().st_size
            with path.open("rb") as data:
                digest = file_digest(data, "sha256").hexdigest()
                data.seek(0)
                store.put(key, data)
            checked_copy(store, key, size, digest)
    except (OSError, ValueError, HTTPException):
        _discard(store, key)
        row = _lock(db, mix_id, "running")
        if row:
            _failure(db, row, "混剪或验帧失败。请检查素材完整性、入点、原声音轨及 FFmpeg。")
            db.commit()
        return

    row = _lock(db, mix_id, "running")
    if not row:
        _discard(store, key)
        return
    try:
        _verify(db, row)
    except (HTTPException, ValueError, OSError):
        _discard(store, key)
        _failure(db, row, "混剪结果未保存。请核对项目权限、素材版本与存储。")
        db.commit()
        return
    row.status, row.finished_at = "waiting_review", now()
    row.actual_frames = frames
    row.output_version_id = output
    row.mp4_size, row.mp4_sha256 = size, digest
    log_event(
        db,
        _actor(row),
        "track_a.mix_rendered",
        mix_id,
        output_version_id=str(output),
        actual_frames=frames,
    )
    db.commit()


def recover(db: Session) -> list[UUID]:
    """Redispatch unclaimed jobs only. An abandoned render requires an explicit new version."""
    cutoff = now()
    entries = db.scalars(
        select(TrackAMix)
        .where(
            (
                (TrackAMix.status == "queued")
                & (TrackAMix.created_at < cutoff - timedelta(minutes=1))
            )
            | ((TrackAMix.status == "running") & (TrackAMix.started_at < cutoff - RUN_TTL))
        )
        .with_for_update(skip_locked=True)
    )
    pending = []
    for row in entries:
        if row.status == "running" or _expired(row.created_at):
            _failure(db, row, "排队或混剪超时。请核对 Worker 后重新提交。")
        else:
            pending.append(row.id)
    db.commit()
    return pending


_MP4 = {"content": {"video/mp4": {"schema": {"type": "string", "format": "binary"}}}}


@router.get(
    "/mixes/{mix_id}/video",
    response_class=Response,
    responses={200: _MP4, 206: _MP4, 416: {"description": "Invalid range"}},
)
def video(
    mix_id: UUID, db: DB, account: Account, store: assets.Store, request: Request
) -> Response:
    row = db.get(TrackAMix, mix_id)
    if not row:
        raise HTTPException(404, "找不到此混剪版本。")
    membership(row.project_id, db, account)
    return media_response(request, lambda out: read_preview(store, row, out))


def read_preview(store: StorageAdapter, row: TrackAMix, target: BinaryIO | None = None) -> None:
    """Approval, selection and playback must verify the same complete artifact."""
    if row.status != "waiting_review" or not row.output_version_id:
        raise HTTPException(409, "混剪预览尚未就绪。")
    try:
        if row.mp4_size and 0 < row.mp4_size <= get_settings().output_bytes:
            checked_copy(
                store,
                _key(row.project_id, row.output_version_id),
                row.mp4_size,
                row.mp4_sha256,
                target,
            )
            return
    except (OSError, ValueError):
        pass
    raise HTTPException(409, "预览文件不可读或校验失败。")
