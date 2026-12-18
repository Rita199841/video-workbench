"""Pydantic schemas for analytics (universal performance profiling & unit economics)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class NumericColumnProfile(BaseModel):
    """Descriptive statistics over non-missing numeric cells (missing never coerced to zero)."""

    model_config = ConfigDict(extra="forbid")

    valid_count: int = Field(ge=1)
    missing_count: int = Field(ge=0)
    min: float
    max: float
    mean: float
    median: float
    sum: float


class IdentityCheck(BaseModel):
    """Deduplication audit over an entity identifier column (e.g. video_id, order_id)."""

    model_config = ConfigDict(extra="forbid")

    column: str
    nonempty_count: int = Field(ge=0)
    unique_count: int = Field(ge=0)
    duplicate_rows_over_first: int = Field(ge=0)
    top_duplicates: list[tuple[str, int]] = Field(default_factory=list)


class DerivedRate(BaseModel):
    """Explicitly labeled numerator/denominator ratio computed only on paired valid rows."""

    model_config = ConfigDict(extra="forbid")

    name: str
    numerator_column: str
    denominator_column: str
    paired_valid_rows: int = Field(ge=0)
    numerator_sum: float
    denominator_sum: float
    rate: float | None = None
    note: str = ""


class UnitEconomicsSummary(BaseModel):
    """Qualified-delivery average AI cost calculation (supports workbench F-11 cost reporting)."""

    model_config = ConfigDict(extra="forbid")

    total_cost_cents: int = Field(ge=0)
    refund_offset_cents: int = Field(default=0, ge=0)
    net_cost_cents: int
    accepted_deliveries: int = Field(ge=0)
    cost_per_accepted_cents: float | None = None
    currency: str = "USD"
    note: str = ""


class MetricsProfileReport(BaseModel):
    """Evidence-first profile report distinguishing facts from missing/unmeasured values."""

    model_config = ConfigDict(extra="forbid")

    generated_at_utc: str
    source: str
    row_count: int = Field(ge=0)
    columns: list[str]
    missing_by_column: dict[str, int]
    numeric_profile: dict[str, NumericColumnProfile]
    identity_checks: dict[str, IdentityCheck]
    derived_rates: list[DerivedRate] = Field(default_factory=list)
    unit_economics: UnitEconomicsSummary | None = None
    caveats: list[str] = Field(default_factory=list)
