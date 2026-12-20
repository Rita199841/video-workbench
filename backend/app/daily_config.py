"""Project-editable rules only. Transport and credentials are server owned."""

import math
import re
from typing import Annotated, Literal, Self

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StringConstraints,
    model_validator,
)

Market = Literal["US", "MY", "PH", "VN", "TH", "ID", "GB", "JP"]
SearchMode = Literal["title", "product", "shop", "brand", "creator", "tag"]
Site = Annotated[str, StringConstraints(pattern=r"^(?:[A-Z]{2}|[0-9]{3})$")]
Query = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
Rate = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]
Quota = Annotated[int, Field(ge=0, le=50)]
Window = Annotated[int, Field(ge=1, le=365)]
Views = Annotated[int, Field(ge=0, le=10**15)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Weights(StrictModel):
    engagement_rate: Rate = 0.5
    views_per_day: Rate = 0.3
    share_rate: Rate = 0.2

    @model_validator(mode="after")
    def total(self) -> Self:
        if not math.isclose(sum(self.model_dump().values()), 1, rel_tol=1e-12):
            raise ValueError("评分权重之和必须为 1。")
        return self


class PoolPolicy(StrictModel):
    published_within_days: Window = 30
    min_views: Views = 3000
    min_engagement_rate: Rate = 0.03
    ranked_candidates: Quota = 15
    high_view_supplement: Quota = 5
    weights: Weights = Field(default_factory=Weights)


def checked_queries(mode: str, values: list[str]) -> list[str]:
    for q in values:
        if re.search(r"[\x00-\x1f]|://|^//", q):
            raise ValueError("不接受 URL 或控制字符。")
        if mode in {"product", "video_ids"} and not re.fullmatch(r"[0-9]{1,32}", q):
            raise ValueError("请使用完整数字 ID。禁止使用科学计数法。")
    return list(dict.fromkeys(values))


class DailyAutomationConfig(PoolPolicy):
    enabled: bool = False
    run_time_local: str = Field(default="07:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    auto_track_a_mix: StrictBool = False
    daily_mix_quota: int = Field(default=1, ge=0, le=10)
    asset_cooldown_days: int = Field(default=7, ge=0, le=90)
    mix_audio_mode: Literal["muted", "ugc_bed"] = "muted"
    mix_template_strategy: Literal["rotate_ready", "latest_ready"] = "rotate_ready"
    daily_video_quota: int = Field(default=1, ge=0, le=20)
    daily_image_quota: int = Field(default=0, ge=0, le=20)
    daily_budget_cap_cents: int = Field(default=500, ge=0, le=10**12)
    sorftime_mode: SearchMode = "title"
    sorftime_queries: list[Query] = Field(default_factory=list, max_length=20)
    sorftime_site: Market = "US"
    sorftime_pages: int = Field(default=1, ge=1, le=5)
    fallback_mode: Literal["existing_pool", "skip_research", "fail"] = "existing_pool"

    @model_validator(mode="after")
    def keywords(self) -> Self:
        self.sorftime_queries = checked_queries(self.sorftime_mode, self.sorftime_queries)
        return self


def rules(pack: dict) -> DailyAutomationConfig:
    return DailyAutomationConfig.model_validate(
        pack.get("extensions", {}).get("daily_automation", {})
    )
