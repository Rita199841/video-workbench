"""Project-editable rules only. Transport and credentials are server owned."""

import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator


class DailyAutomationConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    enabled: bool = False
    run_time_local: str = Field(default="07:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    daily_video_quota: int = Field(default=1, ge=0, le=20)
    daily_image_quota: int = Field(default=0, ge=0, le=20)
    daily_budget_cap_cents: int = Field(default=500, ge=0, le=10**12)
    sorftime_queries: list[
        Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    ] = Field(default_factory=list, max_length=10)
    sorftime_site: Literal["US", "MY", "PH", "VN", "TH", "ID", "GB", "JP"] = "US"
    sorftime_pages: int = Field(default=1, ge=1, le=5)
    fallback_mode: Literal["existing_pool", "skip_research", "fail"] = "existing_pool"

    @field_validator("sorftime_queries")
    @classmethod
    def keywords(cls, values: list[str]) -> list[str]:
        if any(re.search(r"[\x00-\x1f]|://|^//", q) for q in values):
            raise ValueError("只允许关键词。不接受 URL 或控制字符。")
        return list(dict.fromkeys(values))


def rules(pack: dict) -> DailyAutomationConfig:
    return DailyAutomationConfig.model_validate(
        pack.get("extensions", {}).get("daily_automation", {})
    )
