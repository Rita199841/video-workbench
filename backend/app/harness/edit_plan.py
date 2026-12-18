"""Apply only editor-owned fields to the exact returned output. Never accept storage keys."""

from uuid import UUID

from fastapi import HTTPException
from pydantic import Field, field_validator
from sqlalchemy.orm import Session

from app.harness.analysis_schema import Input
from app.harness.story_schema import Short
from app.integrations.caption_style import CaptionStyle
from app.integrations.shot_picture import instructions
from app.models import RenderEdit, RenderRun


class EditShot(Input):
    duration_ms: int = Field(strict=True, ge=500, le=60000)
    subtitle: Short
    caption_style: CaptionStyle | None = None


class EditPlan(Input):
    shots: list[EditShot] = Field(min_length=1, max_length=60)
    asset_version_id: UUID
    picture: Short | None = None

    @field_validator("picture")
    @classmethod
    def supported(cls, value):
        if value:
            instructions(value)
        return value


def sample_key(project: UUID, edit_id: UUID) -> str:
    return f"projects/{project}/render-edits/{edit_id}/sample.mp4"


def resolve(db: Session, base: RenderRun, patch: dict, idx: int, draft: RenderEdit | None):
    old = base.inputs["shots"]
    shots = [dict(s) for s in old]
    styles = dict(base.inputs.get("styles", {}))
    pictures = dict(base.inputs.get("pictures", {}))
    plan = None
    if "edit_id" in patch:
        edit = draft or db.get(RenderEdit, UUID(patch["edit_id"]))
        if (
            not edit
            or str(edit.id) != patch["edit_id"]
            or edit.render_id != base.id
            or edit.output_version_id != base.output_version_id
            or str(edit.comment_id) != patch["comment_id"]
            or (not draft and edit.status != "ready")
        ):
            raise HTTPException(409, "返修草稿尚未就绪或版本不一致。")
        plan = EditPlan.model_validate(edit.payload)
        if len(plan.shots) != len(old):
            raise HTTPException(422, "请保留原分镜数量和顺序。")
        for i, item in enumerate(plan.shots):
            key = str(i)
            if item.caption_style:
                styles[key] = item.caption_style.model_dump()
            else:
                styles.pop(key, None)
            shots[i].update(duration_ms=item.duration_ms, subtitle=item.subtitle)
            if base.inputs.get("soundtrack") and (
                item.duration_ms != old[i]["duration_ms"]
                or (
                    i != idx
                    and (
                        old[i]["subtitle"] != item.subtitle
                        or styles.get(key) != base.inputs.get("styles", {}).get(key)
                    )
                )
            ):
                raise HTTPException(422, "有声版需保留切点。只能修改批注镜头。")
        shots[idx]["asset_version_id"] = str(plan.asset_version_id)
        if plan.picture and not draft:
            if not edit.sample or edit.sample["sha256"] != patch.get("sample_sha256"):
                raise HTTPException(409, "请核对当前样片后再确认。")
            pictures[str(idx)] = {
                "id": str(edit.id),
                "sha256": edit.sample["sha256"],
                "size": edit.sample["size"],
                "source_sha256": edit.sample["source_sha256"],
            }
    else:
        shots[idx].update(subtitle=patch["subtitle"], asset_version_id=patch["asset_version_id"])
    if shots[idx]["asset_version_id"] != old[idx]["asset_version_id"] and not (
        plan and plan.picture
    ):
        pictures.pop(str(idx), None)
    # A previously accepted sample has a fixed frame window. Never stretch it or
    # silently revert it to the source when another shot changes.
    elapsed = previous = 0
    for i, (shot, original) in enumerate(zip(shots, old, strict=True)):
        if (
            str(i) in base.inputs.get("pictures", {})
            and str(i) in pictures
            and not (i == idx and plan and plan.picture)
        ):
            if (elapsed, shot["duration_ms"]) != (previous, original["duration_ms"]):
                raise HTTPException(422, "已采纳样片的时间范围不能改变。请重新生成该镜样片。")
        elapsed += shot["duration_ms"]
        previous += original["duration_ms"]
    return shots, styles, pictures


def check_change(
    base: RenderRun, idx: int, shots: list, sources: dict, styles: dict, patch: dict, draft
):
    before, after = base.inputs["shots"][idx], shots[idx]
    key = str(idx)
    if (draft and draft.payload.get("picture")) or patch.get("sample_sha256"):
        return
    if (
        before["subtitle"].split() == after["subtitle"].split()
        and base.inputs["sources"][before["asset_version_id"]]["sha256"]
        == sources[after["asset_version_id"]]["sha256"]
        and styles.get(key) == base.inputs.get("styles", {}).get(key)
        and before["duration_ms"] == after["duration_ms"]
        and sum(s["duration_ms"] for s in shots[:idx])
        == sum(s["duration_ms"] for s in base.inputs["shots"][:idx])
    ):
        raise HTTPException(422, "字幕及画面素材未发生实质变化。请处理所选批注对应的镜头。")
