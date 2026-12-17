"""Pydantic schemas for image_gen (UGC image generation, review gate, DraftPilot pack)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.integrations.plugin_contracts import ArtifactId, CostReport

CommercialRelation = Literal[
    "none", "owned", "paid_partnership", "gifted", "affiliate", "branded", "unknown"
]
ReviewStatus = Literal["PASS", "HOLD", "REJECT"]


class ImageGenRequest(BaseModel):
    """Domain-agnostic single image generation or reference-guided edit request."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(min_length=1, max_length=4000)
    size: str = Field(default="1024x1536", pattern=r"^\d{3,4}x\d{3,4}$")
    reference_paths: list[str] = Field(default_factory=list, max_length=6)
    negative_prompt: str | None = Field(default=None, max_length=1000)
    prompt_extend: bool = True
    watermark: bool = False


class ImageGenArtifact(BaseModel):
    """Saved image artifact with integrity hash and normalized CostReport."""

    model_config = ConfigDict(extra="forbid")

    output_path: str
    size: str
    size_bytes: int = Field(gt=0)
    sha256: str = Field(min_length=64, max_length=64)
    provider: str
    model: str
    request_id: str | None = None
    cost_report: CostReport


class ImageTextPackage(BaseModel):
    """Carousel / image-text post package ready for preflight review and DraftPilot export."""

    model_config = ConfigDict(extra="forbid")

    package_id: ArtifactId
    image_files: list[str] = Field(min_length=1, max_length=35)
    caption: str = Field(min_length=1, max_length=4000)
    alt_caption: str | None = Field(default=None, max_length=4000)
    hashtags: list[str] = Field(default_factory=list, max_length=30)
    target_platform: str = Field(default="tiktok", min_length=1, max_length=64)
    commercial_relationship: CommercialRelation = "none"
    commercial_disclosure: bool = False
    ai_generated: bool = False
    ai_disclosure: bool = False
    rights_pass: bool = True
    fake_social_proof: bool = False
    minor_visible: bool = False
    minor_safety_confirmed: bool = False
    notes: str = Field(default="", max_length=500)


class ImageTextReviewReport(BaseModel):
    """Universal preflight review result (zero hardcoded SKU/brand assumptions)."""

    model_config = ConfigDict(extra="forbid")

    package_id: str
    target_platform: str
    status: ReviewStatus
    image_count: int = Field(ge=0)
    media_sha256: str | None = None
    commercial_disclosure_required: bool
    ai_disclosure_required: bool
    banned_words_hit: list[str] = Field(default_factory=list)
    issues: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class DraftPilotBundleResult(BaseModel):
    """Summary of exported DraftPilot-compatible image-text ZIPs and 4-column CSV."""

    model_config = ConfigDict(extra="forbid")

    csv_path: str
    manifest_path: str
    bundle_count: int = Field(ge=0)
    bundles: list[dict[str, object]]
