"""Script-storyboard input contract and deterministic checks for review."""

import re
import unicodedata
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.harness.analysis_schema import Approval, Input, OptionalLine, PaidView, Text, Timestamp
from app.projects import Summary

Short = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=128, pattern=r"^[^\x00]*$"),
]


class Brief(Input):
    product: Literal["lamp", "cup"]
    claims: list[Short] = Field(min_length=1, max_length=32)
    forbidden: list[Short] = Field(max_length=64)
    audience: Short
    language: Short = Field(max_length=32)
    duration_sec: int = Field(ge=1, le=60, strict=True)
    aspect_ratio: Literal["9:16"]
    content_format: Literal["demo", "ugc", "talking_head"]


class StoryStart(Input):
    request_key: UUID
    brief: Brief
    asset_version_ids: list[UUID] = Field(min_length=1, max_length=24)
    brief_confirmed: Approval
    approved_provider: Literal["swanyo"]
    approved_model: Short
    approved_reserve_cents: int = Field(strict=True, ge=1, le=10**9)
    allow_external: Approval

    @model_validator(mode="after")
    def approved(self) -> Self:
        if not self.brief_confirmed or not self.allow_external:
            raise ValueError("请确认本次商品信息、外发范围和费用。")
        if len(set(self.asset_version_ids)) != len(self.asset_version_ids):
            raise ValueError("请勿重复选择相同素材。")
        return self


class StoryShot(Input):
    mode: Literal["real_clip"] = "real_clip"
    reference_shot: int = Field(strict=True, ge=1, le=60)
    duration_ms: int = Field(strict=True, ge=500, le=60000)
    purpose: Text
    visual: Text
    voiceover: OptionalLine
    subtitle: Short
    asset_version_id: UUID
    claims: list[Short] = Field(max_length=32)
    acceptance_notes: Text


class Plan(Input):
    shots: list[StoryShot] = Field(min_length=1, max_length=60)

    def validate_bindings(self, brief: dict, report: dict, pool: list[dict]) -> None:
        allowed = {a["version_id"] for a in pool}
        for i, shot in enumerate(self.shots, 1):
            if str(shot.asset_version_id) not in allowed:
                raise ValueError(f"第 {i} 镜未使用本次授权的素材版本。")
            if shot.reference_shot > len(report["shots"]):
                raise ValueError(f"第 {i} 镜引用的参考镜头不存在。")
            if len(set(shot.claims)) != len(shot.claims) or set(shot.claims) - set(brief["claims"]):
                raise ValueError(f"第 {i} 镜仅可标注已确认且不重复的卖点。")


class Revision(Plan):
    request_key: UUID
    previous_version: int = Field(strict=True, ge=1)


class LockScript(Input):
    version_id: UUID
    confirmed: Approval


class VersionView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    run_id: UUID
    actor_id: UUID
    version: int
    created_at: Timestamp
    shots: list[StoryShot]
    issues: list[str]


class StoryView(PaidView):
    project_id: UUID
    analysis_id: UUID
    brief: Brief
    asset_version_ids: list[UUID]
    latest: VersionView | None = None


class StoryPage(BaseModel):
    configured: bool
    provider: str
    model: str
    reserve_cents: int
    budget: Summary
    runs: list[StoryView]


def _plain(value: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKC", value).casefold() if c.isalnum())


def _banned(brief: dict) -> set[str]:
    return {_plain(term) for term in brief["forbidden"]} - {""}


def conflicting_claims(brief: dict) -> bool:
    banned = _banned(brief)
    return any(word in _plain(claim) for claim in brief["claims"] for word in banned)


def review(plan: Plan, brief: dict, reports: list[dict], pool: list[dict]) -> list[str]:
    """Apply the same checks to AI output, manual edits and the final lock."""
    issues: list[str] = []
    if sum(s.duration_ms for s in plan.shots) != brief["duration_sec"] * 1000:
        issues.append("镜头总时长与 Brief 不一致。")
    durations = {a["version_id"]: a["duration_ms"] for a in pool}
    covered: set[str] = set()
    banned = _banned(brief)
    original = {
        cleaned
        for report in reports
        for shot in report["shots"]
        for key in ("dialogue", "subtitle")
        for line in re.split(r"[\r\n]+|\s+/\s+", shot[key])
        if len(cleaned := _plain(line)) >= 3
    }
    for i, shot in enumerate(plan.shots, 1):
        if shot.duration_ms > durations[str(shot.asset_version_id)]:
            issues.append(f"第 {i} 镜超出素材时长。")
        if brief["content_format"] == "talking_head" and not shot.voiceover:
            issues.append(f"第 {i} 镜缺少口播台词。")
        covered.update(shot.claims)
        for value in (shot.purpose, shot.visual, shot.acceptance_notes, *shot.claims):
            text = _plain(value)
            if any(word in text for word in banned):
                issues.append(f"第 {i} 镜含项目禁词。")
                break
    # Also detect a line split over several adjacent shots.
    for field, label in (("subtitle", "字幕"), ("voiceover", "口播")):
        parts = [_plain(getattr(s, field)) for s in plan.shots]
        text = "".join(parts)
        if any(word in text for word in banned):
            issues.append(f"{label}含项目禁词。")
        # Short Latin words such as "red" can occur inside unrelated words.
        # Compare them as whole shot lines, including lines split across cuts.
        lines = set(parts)
        for i, part in enumerate(parts):
            if not part or len(part) >= 4:
                continue
            for following in parts[i + 1:]:
                part += following
                if len(part) > 4:
                    break
                lines.add(part)
        if original.intersection(lines) or any(
            phrase in text for phrase in original if len(phrase) >= 5 or not phrase.isascii()
        ):
            issues.append(f"{label}复用了参考原句。请改写。")
    issues.extend(f"尚未覆盖卖点「{claim}」。" for claim in brief["claims"] if claim not in covered)
    return issues
