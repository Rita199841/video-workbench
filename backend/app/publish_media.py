"""Read the exact G2 artifact selected by the project, never a source clip or client path."""

import re
from hashlib import sha256
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.harness import renders, track_a_mix
from app.integrations.storage import StorageAdapter
from app.integrations.track_a import mix
from app.models import PublishPlan, RenderRun, TitleCandidate, TrackAMix


def metadata(db: Session, project_id: UUID, candidate: TitleCandidate) -> dict:
    """Validate current G2 selection only when proposing a new plan."""
    if candidate.project_id != project_id:
        raise HTTPException(404, "找不到本项目的成片。")
    if not candidate.output_version_id or bool(candidate.mix_id) == bool(candidate.render_id):
        raise HTTPException(409, "标题缺少唯一的成片版本。")
    if candidate.mix_id:
        row = db.get(TrackAMix, candidate.mix_id)
    else:
        row = db.get(RenderRun, candidate.render_id)
    if not row or row.project_id != project_id:
        raise HTTPException(404, "找不到本项目的成片。")
    if (
        row.output_version_id != candidate.output_version_id
        or row.status != "waiting_review"
        or row.review_decision != "approved"
    ):
        raise HTTPException(409, "请核对成片版本和审核结论。")
    if isinstance(row, TrackAMix):
        selected = row.selected
        size, digest, limit = row.mp4_size, row.mp4_sha256, mix.MAX_BYTES
    else:
        root = db.get(RenderRun, row.root_delivery_task_id)
        selected = (
            root
            and root.project_id == project_id
            and root.selected_output_version_id == row.output_version_id
        )
        video = row.artifacts.get("video") if isinstance(row.artifacts, dict) else None
        if not isinstance(video, dict):
            raise HTTPException(409, "成片缺少视频交付记录。")
        size, digest, limit = video.get("size"), video.get("sha256"), renders.FILES["video"][1]
    if not selected:
        raise HTTPException(409, "该版本不是当前选定的成片。")
    _check_meta(size, digest, limit)
    return {"size": size, "sha256": digest}


def _check_meta(size: int, digest: str, limit: int) -> None:
    if (
        type(size) is not int
        or not 1024 <= size <= limit
        or not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        raise HTTPException(409, "成片大小或摘要异常。请核对交付文件。")


def storage_key(project_id: UUID, output: UUID, line: str) -> str:
    if line == "A":
        return track_a_mix._key(project_id, output)
    if line == "B":
        return renders._key(project_id, output, "video")
    raise HTTPException(409, "交付产线无效。")


def check_snapshot(plan: PublishPlan) -> None:
    # The key is private and must match the signed project, line and version exactly.
    # This also protects pre-0018 signatures, which never included a literal key.
    s = plan.snapshot
    if plan.video_storage_key != storage_key(plan.project_id, plan.output_version_id, s["line"]):
        raise HTTPException(409, "计划视频位置与确认版本不符。")
    limit = mix.MAX_BYTES if s["line"] == "A" else renders.FILES["video"][1]
    _check_meta(s["video_size"], s["video_sha256"], limit)


def read_video(store: StorageAdapter, plan: PublishPlan) -> bytes:
    check_snapshot(plan)
    size = plan.snapshot["video_size"]
    try:
        with store.open(plan.video_storage_key) as stream:
            data = stream.read(size + 1)
        if len(data) == size and sha256(data).hexdigest() == plan.snapshot["video_sha256"]:
            return data
    except (OSError, ValueError):
        pass
    raise HTTPException(409, "计划视频缺失或校验失败。请核对原交付文件。")
