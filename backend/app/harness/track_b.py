"""Track B preflight only. No worker submission, media writes or budget reservations."""

import re
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Response
from pydantic import ConfigDict, Field, HttpUrl
from pydantic.alias_generators import to_camel
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets, research
from app.auth import DB, Access, require_editor
from app.harness import storyboard
from app.harness.analysis_schema import Input
from app.harness.story_schema import Short as Label
from app.harness.story_schema import StoryView
from app.media_response import checked_copy
from app.models import AnalysisRun, RenderRun, ScriptVersion, StoryboardRun

router = APIRouter(prefix="/projects/{project_id}/viral-clone/track-b", tags=["track-b"])


class StudioStory(StoryView):
    reference_version_id: UUID


@router.get("/scripts")
def scripts(
    db: DB,
    member: Access,
    response: Response,
    reference_version_id: UUID | None = None,
    offset: research.Offset = 0,
    limit: research.Limit = 20,
) -> list[StudioStory]:
    """Only the active project's confirmed scripts. Never synthesize placeholder slots."""
    response.headers["Cache-Control"] = "private, no-store"
    stmt = (
        select(StoryboardRun, AnalysisRun.asset_version_id)
        .join(AnalysisRun, AnalysisRun.id == StoryboardRun.analysis_id)
        .where(
            StoryboardRun.project_id == member.project_id,
            AnalysisRun.project_id == member.project_id,
            AnalysisRun.status == "confirmed",
            StoryboardRun.status == "confirmed",
        )
        .order_by(StoryboardRun.created_at.desc(), StoryboardRun.id.desc())
    )
    if reference_version_id:
        stmt = stmt.where(AnalysisRun.asset_version_id == reference_version_id)
    return [
        StudioStory(**storyboard._view(db, run).model_dump(), reference_version_id=ref)
        for run, ref in db.execute(stmt.offset(offset).limit(limit))
    ]


class Timeline(Input):
    render_id: UUID
    story: StudioStory


@router.get("/timeline")
def timeline(
    db: DB, member: Access, response: Response, render_id: UUID | None = None
) -> Timeline:
    """Resolve a completed delivery within the current project, including earlier revisions."""
    response.headers["Cache-Control"] = "private, no-store"
    stmt = (
        select(RenderRun, StoryboardRun, AnalysisRun.asset_version_id)
        .join(StoryboardRun, RenderRun.storyboard_id == StoryboardRun.id)
        .join(AnalysisRun, StoryboardRun.analysis_id == AnalysisRun.id)
        .where(
            RenderRun.project_id == member.project_id,
            StoryboardRun.project_id == member.project_id,
            AnalysisRun.project_id == member.project_id,
            RenderRun.output_version_id.is_not(None),
            StoryboardRun.status == "confirmed",
        )
        .order_by(RenderRun.finished_at.desc(), RenderRun.id.desc())
        .limit(1)
    )
    if render_id is not None:
        stmt = stmt.where(RenderRun.id == render_id)
    row = db.execute(stmt).first()
    if not row:
        raise HTTPException(404, "当前项目没有对应的已完成成片。")
    render, run, ref = row
    story = StudioStory(**storyboard._view(db, run).model_dump(), reference_version_id=ref)
    if not story.latest or story.latest.id != render.script_version_id:
        raise HTTPException(409, "成片与分镜版本不匹配。")
    return Timeline(render_id=render.id, story=story)


class Contract(Input):
    model_config = ConfigDict(alias_generator=to_camel)


class Slot(Contract):
    id: Label
    start_sec: float = Field(strict=True, ge=0, lt=60)
    end_sec: float = Field(strict=True, gt=0, le=60)
    risk: Literal["low", "medium", "high"]


class RealSlot(Slot):
    mode: Literal["real_clip", "fallback_real_clip"]
    clip_version_id: UUID


class SwapSlot(Slot):
    swap_source_version_id: UUID
    visual_lock_version_id: UUID
    fallback_clip_version_id: UUID | None = None


class ObjectSlot(SwapSlot):
    mode: Literal["swap_object"]
    provider: Literal[
        "swanyo_kling",
        "swanyo_seedance",
        "bailian_wan",
        "bailian_kling",
        "wan_vace_local",
        "jimeng",
    ] = "swanyo_kling"


class CharacterSlot(SwapSlot):
    mode: Literal["swap_character"]
    provider: Literal["wan_animate_local", "jimeng"] = "wan_animate_local"


TrackBSlot = Annotated[RealSlot | ObjectSlot | CharacterSlot, Field(discriminator="mode")]


class TrackBSubmission(Contract):
    project_id: UUID
    script_version_id: UUID
    idempotency_key: Label
    reference_url: HttpUrl
    reference_version_id: UUID
    slots: list[TrackBSlot] = Field(min_length=1, max_length=60)
    skip_pilot: bool = Field(strict=True)
    decision: Literal["standard", "force", "fallback"]


class TrackBValidation(Contract):
    status: Literal["validated_only"] = "validated_only"
    swap_count: int
    pilot_slot_id: str | None
    reference_changed: bool
    message: str


def _reference(
    data: TrackBSubmission, db: Session, store: assets.Store, analysis: AnalysisRun
) -> None:
    if analysis.asset_version_id != data.reference_version_id:
        raise HTTPException(422, "参考版本与锁定拆解不一致。")
    asset, media = assets.preview_version(db, data.reference_version_id)
    if asset.project_id != data.project_id or media.sha256 != analysis.asset_sha256:
        raise HTTPException(422, "参考文件已变更。")
    url = data.reference_url
    if (
        url.username
        or url.password
        or not asset.reference_url
        or url != HttpUrl(asset.reference_url)
    ):
        raise HTTPException(422, "来源链接与授权参考不符。")
    try:
        checked_copy(store, media.storage_key, media.size_bytes, media.sha256)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(422, "waiting_input · 参考视频缺失或损坏。") from exc


def _slots(data: TrackBSubmission, shots: list[dict], allowed: set[UUID]) -> list[SwapSlot]:
    if len(data.slots) != len(shots):
        raise HTTPException(422, "槽位数量与锁定脚本不一致。")
    versions = set()
    swaps = []
    for slot, shot in zip(data.slots, shots, strict=True):
        # verify_script rebuilt the contiguous windows and stable IDs from the locked inputs.
        if (
            slot.id != shot["shot_id"]
            or slot.start_sec != shot["start_ms"] / 1000
            or slot.end_sec != shot["end_ms"] / 1000
        ):
            raise HTTPException(422, "请按锁定脚本的镜号、顺序和时间段提交。")
        if isinstance(slot, RealSlot):
            versions.add(slot.clip_version_id)
            continue
        if slot.risk != "high" and re.search(
            r"hand|finger|person|people|human|actor|face|手|指|人物|人脸|面部|真人",
            shot["visual"],
            re.IGNORECASE,
        ):
            raise HTTPException(422, "涉及手部或人物的替换镜头须标为高风险。")
        swaps.append(slot)
        versions.update((slot.swap_source_version_id, slot.visual_lock_version_id))
        if slot.fallback_clip_version_id:
            versions.add(slot.fallback_clip_version_id)
        # Check the original sources, locks and fallback clips before removing any high-risk swaps.
        elif slot.risk == "high" and data.decision == "fallback":
            raise HTTPException(422, "缺少降级实拍。")
    if not versions <= allowed:
        raise HTTPException(422, "素材必须来自本次锁定的授权素材池。")
    return swaps


def _gate(data: TrackBSubmission, swaps: list[SwapSlot]) -> tuple[int, str | None]:
    high = any(s.risk == "high" for s in swaps)
    if data.skip_pilot and len(swaps) < 2:
        raise HTTPException(422, "仅多镜替换可申请跳过先验。")
    if data.decision == "fallback":
        if not high:
            raise HTTPException(422, "无高风险替换镜可降级。")
        swaps = [s for s in swaps if s.risk != "high"]
    elif (high or data.skip_pilot) != (data.decision == "force"):
        raise HTTPException(422, "请核对高风险试跑和跳过先验的确认选项。")
    if len(swaps) < 2 or (data.skip_pilot and data.decision != "fallback"):
        return len(swaps), None
    priority = {"low": 0, "medium": 1, "high": 2}
    return len(swaps), max(swaps, key=lambda s: priority[s.risk]).id


@router.post("/validate")
def validate_track_b(
    data: TrackBSubmission, db: DB, member: Access, store: assets.Store
) -> TrackBValidation:
    """No reservations, media writes, or external calls. Render still uses the locked script."""
    require_editor(member)
    pid = member.project_id
    if data.project_id != pid:
        raise HTTPException(422, "提交的所属项目与路径不一致。")
    run = db.scalar(
        select(StoryboardRun)
        .join(ScriptVersion, ScriptVersion.run_id == StoryboardRun.id)
        .where(ScriptVersion.id == data.script_version_id, StoryboardRun.project_id == pid)
    )
    if not run:
        raise HTTPException(404, "分镜不可访问。")
    script = storyboard.locked_version(db, run, data.script_version_id)
    shots = []
    start = 0
    for i, shot in enumerate(script.shots, 1):
        end = start + shot["duration_ms"]
        shots.append(dict(shot, shot_id=f"S{i:02d}", start_ms=start, end_ms=end))
        start = end
    swaps = _slots(data, shots, {UUID(x) for x in run.asset_version_ids})
    count, pilot = _gate(data, swaps)
    _reference(data, db, store, db.get_one(AnalysisRun, run.analysis_id))
    return TrackBValidation(
        swapCount=count,
        pilotSlotId=pilot,
        referenceChanged=False,
        message="预检通过。未派发任务、未预留费用。实际制作仍使用锁定分镜。",
    )
