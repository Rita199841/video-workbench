"""Plugin value types shared across providers and the project API."""

from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter

from app.integrations.track_a.adapter import Category as CategoryCode
from app.projects import Label, PackConfig, checked_pack

# These identifiers become filename stems in the CLI plugins.
ArtifactId = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[^/\\:\x00-\x1f]+$")]


class CategorySpec(BaseModel):
    """Dynamic shot/asset category provided by the active project's Domain Pack."""

    model_config = ConfigDict(extra="forbid", strict=True)

    code: CategoryCode
    name: Label
    description: str = Field(min_length=1, max_length=500)
    visual_cues: list[str] = Field(default_factory=list, max_length=16)


def validate_pack(raw: object) -> PackConfig:
    return checked_pack(TypeAdapter(PackConfig).validate_python(raw))


def shot_categories(pack: PackConfig) -> list[CategorySpec]:
    raw = pack.get("extensions", {}).get("shot_categories", [])
    if not isinstance(raw, list):
        raise ValueError("pack_config.extensions.shot_categories 必须是数组。")
    return [CategorySpec.model_validate(item) for item in raw]


class CostReport(BaseModel):
    """Per-call usage and cost record returned by paid model providers.

    Amounts are in the minor unit of currency. Always call to_paid_usage before settlement.
    """

    model_config = ConfigDict(extra="forbid", strict=True)

    provider: str = Field(min_length=1, max_length=64)
    model: str = Field(min_length=1, max_length=128)
    slot: Literal["orchestrator", "vision_analyst", "creative_copy", "fast_utility"]
    input_tokens: int = Field(default=0, ge=0)
    cached_input_tokens: int = Field(default=0, ge=0)
    output_tokens: int = Field(default=0, ge=0)
    amount_cents: int | None = Field(default=None, ge=0)
    currency: Literal["USD", "CNY"] = "USD"
    pricing_source: Literal["exact", "estimated", "zero_mock", "unknown"] = "exact"
    needs_reconciliation: bool = False
    request_id: str | None = None


def estimate_usd_cents(
    *,
    input_tokens: int,
    output_tokens: int,
    cached_input_tokens: int = 0,
    input_usd_per_1m: float,
    output_usd_per_1m: float,
    cached_input_usd_per_1m: float | None = None,
) -> int:
    """Compute ceiling integer cents from token usage so budget checks never undercount."""
    uncached = max(0, input_tokens - cached_input_tokens)
    cached_rate = input_usd_per_1m if cached_input_usd_per_1m is None else cached_input_usd_per_1m
    cents = (
        uncached * Decimal(str(input_usd_per_1m))
        + cached_input_tokens * Decimal(str(cached_rate))
        + output_tokens * Decimal(str(output_usd_per_1m))
    ) / 10_000
    return max(0, int(cents.to_integral_value(rounding=ROUND_CEILING)))
