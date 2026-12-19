"""Typed human evidence. URLs, credentials, executable names and provider quotes are not inputs."""

from datetime import date
from typing import Annotated, Literal, Self
from uuid import UUID

from fastapi import HTTPException
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)
from sqlalchemy import select
from sqlalchemy.orm import Session

from app import assets
from app.harness import renders, track_a, track_a_mix
from app.harness.model_router import Gate, Track
from app.harness.story_schema import Brief
from app.harness.title_rewrite import Direction
from app.integrations.tts_analytics.boards import commerce
from app.models import ResearchItem

Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1500, pattern=r"^[^\x00]+$"),
]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Trend(Input):
    start: date | None = None
    end: date | None = None
    market: Text | None = None
    independent_creators: int | None = Field(default=None, ge=0, strict=True)
    commerce_signal: Literal["verified", "weak", "none", "unknown"] = "unknown"
    attention: StrictBool | None = None
    stale: StrictBool | None = None
    product_match: StrictBool | None = None
    novelty_only: StrictBool | None = None
    remaining_days: int | None = Field(default=None, ge=0, strict=True)
    lead_days: int | None = Field(default=None, ge=0, strict=True)
    evidence: Text | None = None


class Decode(Input):
    segments: list[track_a.Line] = Field(min_length=1, max_length=60)
    inventory: list[track_a.Stock] = Field(max_length=100)
    previous_run_id: UUID | None = None


def _confirmed(value: bool) -> bool:
    if not value:
        raise ValueError("需明确确认本次输入。")
    return value


Confirmed = Annotated[StrictBool, AfterValidator(_confirmed)]


class Story(Input):
    brief: Brief
    asset_version_ids: list[UUID] = Field(min_length=1, max_length=24)
    brief_confirmed: Confirmed

    @model_validator(mode="after")
    def distinct(self) -> Self:
        if len(set(self.asset_version_ids)) != len(self.asset_version_ids):
            raise ValueError("素材版本不能重复。")
        return self


class Mix(Input):
    shots: list[track_a_mix.Pick] = Field(min_length=1, max_length=60)
    audio_version_id: UUID | None = None
    audio_rights: Text | None = Field(default=None, max_length=300)
    previous_mix_id: UUID | None = None
    confirmed: Confirmed


class Render(Input):
    script_version_id: UUID
    confirmed: Confirmed
    soundtrack: renders.render_audio.Soundtrack | None = None


class Rewrite(Input):
    candidate_id: UUID
    direction: Direction
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")


class RunInputs(Input):
    research_item_id: UUID | None = None
    asset_version_id: UUID | None = None
    trend: Trend | None = None
    preflight: Decode | None = None
    storyboard: Story | None = None
    mix: Mix | None = None
    render: Render | None = None
    title_rewrite: Rewrite | None = None
    publish_plan_id: UUID | None = None


class Command(Input):
    request_id: str = Field(min_length=1, max_length=128, pattern=r"^[a-zA-Z0-9_.:-]+$")


class Create(Command):
    goal: Text
    track: Track = "auto"
    research_item_id: UUID | None = None
    asset_version_id: UUID | None = None
    auto_advance: StrictBool = False
    rewrite_title: StrictBool = False
    inputs: RunInputs = Field(default_factory=RunInputs)

    @model_validator(mode="after")
    def unique_source(self) -> Self:
        if self.inputs.research_item_id or self.inputs.asset_version_id:
            raise ValueError("创建时请在顶层指定来源。")
        return self


class Authorization(Input):
    step_id: UUID
    reserve_cents: int = Field(gt=0, le=10**9, strict=True)
    allow_external: StrictBool


class GateResolution(Command):
    gate: Gate
    decision: Literal["approve", "reject", "revise"]
    note: Text | None = None
    step_id: UUID | None = None
    inputs: RunInputs = Field(default_factory=RunInputs)
    authorization: Authorization | None = None
    skip: StrictBool = False
    replacement_job_id: UUID | None = None


def scoped(db: Session, table, pid: UUID, ident: UUID):
    row = db.scalar(select(table).filter_by(id=ident, project_id=pid))
    if not row:
        raise HTTPException(404, "项目内未找到该记录。")
    return row


def inspect_inputs(db: Session, pid: UUID, data: RunInputs, track: Track) -> dict:
    item = scoped(db, ResearchItem, pid, data.research_item_id) if data.research_item_id else None
    vid = data.asset_version_id or (item.asset_version_id if item else None)
    verified, blocking, conflicts, optional = [], [], [], []
    if vid:
        asset, version = assets.preview_version(db, vid)
        if asset.project_id != pid:
            raise HTTPException(404, "素材版本不可访问。")
        if not item and asset.scope == "reference_only":
            item = db.scalar(select(ResearchItem).filter_by(project_id=pid, asset_version_id=vid))
        if item and (
            item.asset_version_id != vid
            or asset.scope != "reference_only"
            or asset.reference_url != item.source_url
        ):
            conflicts.append("research_item_id/asset_version_id")
        if track == "b" and asset.scope != "reference_only":
            conflicts.append("reference_only")
        verified.append("asset_version_id")
    else:
        blocking.append("asset_version_id")
    if item:
        verified.append("research_item_id")
    elif track == "b" or not vid:
        blocking.append("research_item_id")
    if data.trend and data.trend.start and data.trend.end and data.trend.start > data.trend.end:
        conflicts.append("observation_window")
    metrics = (item.metrics_json or {}) if item else {}
    tts = metrics if metrics.get("source") == "tts_official" else metrics.get("tts")
    if tts and (
        not tts.get("evidence_id")
        or tts["video_id"] != metrics.get("video_id")
        or (tts is metrics and tts["evidence_id"] != item.evidence_id)
    ):
        tts = None
    if not data.trend and not tts:
        optional.append("trend_metrics")
    return {
        **({"tts": {k: v for k, v in tts.items() if k != "sorftime"}} if tts else {}),
        "VERIFIED": verified,
        "MISSING": {"blocking": blocking, "non_blocking": optional},
        "CONTRADICTORY": conflicts,
        "research_item_id": str(item.id) if item else None,
        "source_type": item.source_type if item else None,
        "asset_version_id": str(vid) if vid else None,
        "asset_scope": asset.scope if vid else None,
        "asset_sha256": version.sha256 if vid else None,
    }


def evidence_card(source: dict, trend: Trend) -> dict:
    tts = source.get("tts")
    if tts:
        # Only server-imported observations can supply these facts. Never override a
        # human mismatch, stale window or explicit weak/negative signal.
        matching = (
            (not trend.market or trend.market.upper() == tts["market"])
            and (not trend.start or trend.start.isoformat() == tts["start"])
            and (not trend.end or trend.end.isoformat() == tts["end"])
        )
        verified = matching and tts["commerce_verified"] and commerce(tts)
        defaults = dict(
            start=tts["start"],
            end=tts["end"],
            market=tts["market"],
            independent_creators=tts["independent_creators"] if matching else None,
            commerce_signal="verified" if verified else "unknown",
            product_match=True if tts["target_product_id"] else None,
            evidence=tts["evidence_id"],
        )
        explicit = trend.model_dump(exclude_none=True, exclude_unset=True)
        if explicit.get("commerce_signal") == "unknown":
            explicit.pop("commerce_signal")
        trend = Trend.model_validate(defaults | explicit)
    facts = trend.model_dump(mode="json")
    missing = [k for k, v in facts.items() if v is None or v == "unknown"]
    creators = trend.independent_creators
    too_late = (
        trend.lead_days is not None
        and trend.remaining_days is not None
        and trend.lead_days > trend.remaining_days
    )
    if trend.stale or trend.novelty_only or trend.product_match is False or too_late:
        recommendation = "SKIP"
    elif trend.attention and trend.commerce_signal != "verified":
        recommendation = "HOOK_INSPIRATION_ONLY"
    elif (
        trend.start
        and trend.end
        and trend.start < trend.end
        and trend.market
        and creators is not None
        and creators >= 2
        and trend.commerce_signal == "verified"
        and trend.product_match
        and trend.evidence
    ):
        recommendation = "GO_PILOT"
    else:
        recommendation = "HOLD_NEED_DATA"
    if tts:
        facts["tts"] = {
            k: tts[k]
            for k in (
                "evidence_id",
                "currency",
                "attributed_gmv",
                "ctor",
                "video_finish_rate",
                "product_clicks",
                "views",
                "reason",
                "target_product_id",
                "detail_status",
            )
        }
    return {
        "source_id": source["research_item_id"],
        "source_type": source["source_type"],
        "observation_window": {k: facts[k] for k in ("start", "end", "market")},
        "creator_breadth": creators,
        "commerce_signal": trend.commerce_signal,
        "recommendation": recommendation,
        "FACT": {
            k: v
            for k, v in facts.items()
            if k not in missing and k not in {"remaining_days", "lead_days"}
        },
        "ESTIMATE": {k: facts[k] for k in ("remaining_days", "lead_days") if k not in missing},
        "ASSUMPTION": ["先验证小批量留存和点击。不得将短期峰值线性放大。"],
        "UNKNOWN": missing,
        "quality": {"GO_PILOT": "PASS", "SKIP": "REJECT"}.get(recommendation, "HOLD"),
    }
