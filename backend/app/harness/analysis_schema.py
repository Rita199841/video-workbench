"""video-analysis v1. Times are relative to the stored MP4."""

from datetime import UTC, datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from app.projects import Summary

Text = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=1, max_length=1000, pattern=r"^[^\x00]*$"),
]
OptionalLine = Annotated[
    str, StringConstraints(strip_whitespace=True, max_length=1000, pattern=r"^[^\x00]*$")
]
Approval = Annotated[bool, Field(strict=True)]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Start(Input):
    request_key: UUID
    asset_version_id: UUID
    approved_provider: Literal["swanyo"]
    approved_model: str = Field(min_length=1, max_length=128)
    approved_reserve_cents: int = Field(ge=1, le=10**9, strict=True)
    allow_external: Approval

    @field_validator("allow_external")
    @classmethod
    def consent(cls, value: bool) -> bool:
        if not value:
            raise ValueError("须明确同意本次外发。")
        return value


class Shot(Input):
    start_ms: int = Field(strict=True, ge=0)
    end_ms: int = Field(strict=True, ge=1, le=300_000)
    visual: Text
    dialogue: OptionalLine
    subtitle: OptionalLine
    transition: OptionalLine
    audio: Text
    rhythm: Text
    purpose: Text
    hypothesis: Text
    uncertain: bool = Field(strict=True)


class Report(Input):
    hook: Text
    summary: Text
    adaptation: Text
    shots: list[Shot] = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def contiguous(self) -> Self:
        start = 0
        for shot in self.shots:
            if shot.start_ms != start or shot.end_ms <= start:
                raise ValueError("镜头从 0 毫秒开始。首尾连续且时长大于零。")
            start = shot.end_ms
        return self

    def checked(self, duration_ms: int) -> dict:
        if self.shots[-1].end_ms != duration_ms:
            raise ValueError("拆解未覆盖原片完整时长。")
        return self.model_dump(mode="json")


class Confirm(Input):
    report: Report
    confirmed: Approval

    @model_validator(mode="after")
    def reviewed(self) -> Self:
        if not self.confirmed or any(s.uncertain for s in self.report.shots):
            raise ValueError("请先核实每一镜并确认关键事实。")
        return self


class RunView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    item_id: UUID
    asset_version_id: UUID
    actor_id: UUID
    skill_version: str
    status: Literal[
        "queued", "running", "waiting_review", "confirmed", "failed", "needs_reconciliation"
    ]
    provider: str
    model: str
    reserve_cents: int
    charge_id: UUID | None
    usage: dict
    report: Report | None
    confirmed_report: Report | None
    confirmed_by: UUID | None
    error: str | None
    created_at: datetime
    confirmed_at: datetime | None

    @field_validator("created_at", "confirmed_at")
    @classmethod
    def normalize_time(cls, value: datetime | None) -> datetime | None:
        if value is None:
            return None
        return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


class Dashboard(BaseModel):
    configured: bool
    provider: str
    model: str
    reserve_cents: int
    budget: Summary
    runs: list[RunView]
