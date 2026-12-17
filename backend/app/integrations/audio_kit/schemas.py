"""Pydantic schemas for audio_kit (timed voiceover, UGC bed, mix, and clearance)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.plugin_contracts import ArtifactId, CostReport

BedMood = Literal["lifestyle_warm", "upbeat_clean", "minimal_ambient"]
AudioRightsTier = Literal[
    "procedural_original",
    "licensed_commercial_tts",
    "cml_platform_only",
    "licensed_third_party",
    "preview_only_non_commercial",
    "unknown_hold",
]


class VoiceLineInput(BaseModel):
    """Single spoken line to synthesize, optionally constrained to a target slot duration."""

    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=1000)
    line_id: ArtifactId | None = None
    target_duration_ms: int | None = Field(default=None, gt=0)
    gap_after_ms: int | None = Field(default=None, ge=0, le=10_000)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)


class TimedLineResult(BaseModel):
    """Exact timing metadata for one synthesized line in the assembled voiceover track."""

    model_config = ConfigDict(extra="forbid")

    index: int = Field(ge=1)
    line_id: str
    text: str
    start_ms: int = Field(ge=0)
    speech_end_ms: int = Field(gt=0)
    end_ms: int = Field(gt=0)
    speech_duration_ms: int = Field(gt=0)
    segment_duration_ms: int = Field(gt=0)
    target_duration_ms: int | None = None
    applied_tempo: float = Field(default=1.0, gt=0)
    needs_human_review: bool = False
    review_note: str | None = None


class AudioProbe(BaseModel):
    """Verified FFprobe/volumedetect metrics for an audio asset."""

    model_config = ConfigDict(extra="forbid")

    path: str
    duration_ms: int = Field(gt=0)
    sample_rate: int = Field(gt=0)
    channels: int = Field(ge=1)
    codec: str
    mean_volume_db: float | None = None
    max_volume_db: float | None = None
    is_effectively_silent: bool = False


class TrackRightsEntry(BaseModel):
    """Single audio layer's origin and commercial usage clearance status."""

    model_config = ConfigDict(extra="forbid")

    layer: Literal["voiceover", "music_bed", "sfx"]
    source_label: str = Field(min_length=1, max_length=200)
    rights_tier: AudioRightsTier
    commercial_cleared: bool
    cross_platform_allowed: bool
    notes: str = Field(default="", max_length=400)


class AudioClearanceManifest(BaseModel):
    """Publish-gate audio clearance record preserving clean voice master provenance."""

    model_config = ConfigDict(extra="forbid")

    voice_master_preserved: bool
    all_layers_commercial_cleared: bool
    cross_platform_ready: bool
    layers: list[TrackRightsEntry]
    action_required: list[str] = Field(default_factory=list)


class AudioKitResult(BaseModel):
    """Complete output of an audio_kit synthesis + zero-copyright bed + mix run."""

    model_config = ConfigDict(extra="forbid")

    voice_master_path: str
    srt_path: str
    timing_json_path: str
    bed_path: str | None = None
    mixed_master_path: str | None = None
    voice_probe: AudioProbe
    mixed_probe: AudioProbe | None = None
    lines: list[TimedLineResult]
    clearance: AudioClearanceManifest
    cost_report: CostReport | None = None
    warnings: list[str] = Field(default_factory=list)
