"""Pydantic schemas for media_prep pipeline outputs and workbench handoff."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.plugin_contracts import ArtifactId, CategoryCode, CostReport

TagCategory = CategoryCode | Literal["UNKNOWN"]
RecommendedRole = Literal["钩子", "铺垫", "背书", "对比", "使用", "CTA", "UNASSIGNED"]


class VideoProbe(BaseModel):
    """Technical metadata probed from the original source video."""

    model_config = ConfigDict(extra="forbid")

    source_path: str
    size_bytes: int = Field(gt=0)
    sha256: str = Field(min_length=64, max_length=64)
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    fps: float = Field(gt=0)
    duration_ms: int = Field(gt=0)
    video_codec: str = Field(min_length=1)
    has_audio: bool = False
    audio_codec: str | None = None
    audio_sample_rate: int | None = None
    is_4k: bool = False


class ShotCandidate(BaseModel):
    """A locally detected shot boundary derived deterministically via FFmpeg."""

    model_config = ConfigDict(extra="forbid")

    shot_id: ArtifactId
    shot_index: int = Field(ge=1)
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    duration_ms: int = Field(gt=0)
    is_black_filtered: bool = False
    black_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    thumbnail_path: str | None = None
    sliced_path: str | None = None


class ProxyArtifact(BaseModel):
    """Low-bitrate 720p proxy suitable for both GPT-6.3 Astra `video_read` and Web preview."""

    model_config = ConfigDict(extra="forbid")

    proxy_path: str
    width: int = Field(gt=0)
    height: int = Field(gt=0)
    size_bytes: int = Field(gt=0)
    duration_ms: int = Field(gt=0)
    within_astra_limit: bool
    contact_sheet_path: str | None = None


class ShotTag(BaseModel):
    """Semantic classification for a single shot produced by `vision_analyst`."""

    model_config = ConfigDict(extra="forbid")

    shot_id: str = Field(min_length=1, max_length=64)
    category_code: TagCategory = "UNKNOWN"
    secondary_categories: list[CategoryCode] = Field(default_factory=list, max_length=4)
    confidence: float = Field(ge=0.0, le=1.0)
    visual_summary: str = Field(min_length=1, max_length=500)
    audio_cue: str = Field(default="", max_length=300)
    quality_score: float = Field(default=0.8, ge=0.0, le=1.0)
    usable: bool = True
    reject_reason: str | None = Field(default=None, max_length=200)
    recommended_role: RecommendedRole = "UNASSIGNED"
    needs_human_review: bool = False


class WorkbenchStockDraft(BaseModel):
    """Ready-to-review inventory item aligned with video-workbench Track A Stock."""

    model_config = ConfigDict(extra="forbid")

    shot_id: str
    source_path: str
    sliced_path: str | None = None
    thumbnail_path: str | None = None
    start_ms: int = Field(ge=0)
    end_ms: int = Field(gt=0)
    duration_ms: int = Field(gt=0)
    category_code: TagCategory
    confidence: float = Field(ge=0.0, le=1.0)
    usable: bool
    needs_human_review: bool
    visual_summary: str


class MediaPrepResult(BaseModel):
    """Complete output of an upgraded Batch B preprocessing + dynamic tagging run."""

    model_config = ConfigDict(extra="forbid")

    source_id: str = Field(min_length=1, max_length=64)
    probe: VideoProbe
    proxy: ProxyArtifact | None = None
    shots: list[ShotCandidate]
    tags: list[ShotTag] = Field(default_factory=list)
    inventory_draft: list[WorkbenchStockDraft] = Field(default_factory=list)
    cost_report: CostReport | None = None
    warnings: list[str] = Field(default_factory=list)
