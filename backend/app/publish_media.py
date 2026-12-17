"""Read the exact G2 artifact selected by the project, never a source clip or client path."""

import re
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy.orm import Session

from app.harness import renders, track_a_mix
from app.integrations.storage import StorageAdapter
from app.integrations.track_a import mix
from app.models import RenderRun, TitleCandidate, TrackAMix


def _source(
    db: Session, project_id: UUID, candidate: TitleCandidate
) -> tuple[TrackAMix | RenderRun, dict]:
    # The caller holds the same current-delivery lock as titles._target. Check both
    # sides of the title association again before resolving a private storage key.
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
    if (
        type(size) is not int
        or not 1024 <= size <= limit
        or not isinstance(digest, str)
        or not re.fullmatch("[a-f0-9]{64}", digest)
    ):
        raise HTTPException(409, "成片大小或摘要异常。请核对交付文件。")
    return row, {"size": size, "sha256": digest}


def metadata(db: Session, project_id: UUID, candidate: TitleCandidate) -> dict:
    """Check the batch size from trusted records before opening any files."""
    return _source(db, project_id, candidate)[1]


def read_video(
    db: Session, store: StorageAdapter, project_id: UUID, candidate: TitleCandidate
) -> bytes:
    row, meta = _source(db, project_id, candidate)
    if isinstance(row, TrackAMix):
        return track_a_mix.read_preview(store, row)
    key = renders._key(project_id, row.output_version_id, "video")
    return renders._read(store, key, meta, "video")
