"""Publish plan, handoff, and operator receipt schemas."""

from datetime import UTC, datetime
from typing import Annotated, Literal
from urllib.parse import urlsplit
from uuid import UUID

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    Field,
    StrictBool,
    field_validator,
    model_validator,
)

from app.title_schema import Input, Short

type Digest = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
type Outcome = Literal["success", "failed", "timeout"]
type State = Literal[
    "exported",
    "simulated",
    "failed",
    "needs_review",
    "confirmed_sent",
    "retry_allowed",
    "push_queued",
    "pushing",
    "draft_saved",
]


def _utc(value: datetime) -> datetime:
    # SQLite drops the zone on read. Our database instants are always stored as UTC.
    return value.astimezone(UTC) if value.tzinfo else value.replace(tzinfo=UTC)


type Instant = Annotated[datetime, AfterValidator(_utc)]


class Command(Input):
    request_id: UUID


class Save(Command):
    candidate_id: UUID
    previous_id: UUID | None = None
    account: str = Field(pattern=r"^@?[a-zA-Z0-9_.-]{1,64}$")
    title: str = Field(min_length=1, max_length=160)
    hashtags: list[Short] = Field(min_length=3, max_length=8)
    product_url: str = Field(max_length=2048)
    scheduled_at: AwareDatetime

    @field_validator("product_url")
    @classmethod
    def safe_url(cls, v: str) -> str:
        # Store an operator-supplied link only. No remote lookup or redirection.
        if not v.isprintable() or "\\" in v or any(ch.isspace() for ch in v):
            raise ValueError("请核对商品链接。")
        url = urlsplit(v)
        if (
            url.scheme != "https"
            or not url.hostname
            or url.username is not None
            or url.password is not None
            or url.port not in (None, 443)
        ):
            raise ValueError("请填写不含凭据的 HTTPS 商品链接。")
        return v

    @field_validator("scheduled_at", mode="before")
    @classmethod
    def explicit_time(cls, v):
        if not isinstance(v, str) or "T" not in v:
            raise ValueError("请提供含时区的日期和时间。")
        return v


class Checklist(Input):
    video: StrictBool
    account: StrictBool
    copy_checked: StrictBool = Field(alias="copy")
    tags: StrictBool
    product: StrictBool
    schedule: StrictBool

    @model_validator(mode="after")
    def complete(self):
        if not all(self.model_dump().values()):
            raise ValueError("请逐项确认成片、账号、文案、标签、商品链接和排期。")
        return self


class Confirm(Command):
    digest: Digest
    checks: Checklist


class Export(Command):
    plan_ids: list[UUID] = Field(min_length=1, max_length=10)

    @field_validator("plan_ids")
    @classmethod
    def distinct(cls, ids: list[UUID]) -> list[UUID]:
        if len(set(ids)) != len(ids):
            raise ValueError("请勿重复选择计划。")
        return ids


class Simulate(Command):
    outcome: Outcome
    plan_id: UUID
    video_sha256: Digest
    caption_sha256: Digest


type Resolution = Literal["confirmed_sent", "retry_allowed"]


class Resolve(Command):
    outcome: Resolution
    reason: str = Field(min_length=1, max_length=500, pattern=r"^[^\x00]*$")

    @field_validator("reason")
    @classmethod
    def require_reason(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("请记录核实依据。")
        return value.strip()


class Source(BaseModel):
    selection: str = Field(default="", exclude=True)
    candidate_id: UUID
    output_version_id: UUID
    line: Literal["A", "B"]
    label: str
    title: str
    hashtags: list[str]
    version: int
    video_sha256: str
    video_size: int
    blockers: list[str]


class Plan(Source):
    device_key: str | None = None
    channel_name: str | None = None
    platform: str | None = None
    id: UUID
    root_id: UUID
    previous_id: UUID | None
    account: str
    product_url: str
    scheduled_at: str
    caption_sha256: Digest
    digest: Digest
    status: Literal["draft", "confirmed", "stale", "superseded"]
    created_at: Instant
    confirmed_at: Instant | None


class Receipt(BaseModel):
    id: UUID
    outcome: Outcome | Resolution
    created_at: Instant
    reason: str


class Item(BaseModel):
    attempt_id: UUID
    plan_id: UUID
    account: str
    row: int
    video_sha256: Digest
    caption_sha256: Digest
    status: State
    receipts: list[Receipt]
    delivery_channel: Literal["offline_zip", "draftpilot"] = "offline_zip"
    device_key: str | None = None
    published_url: str | None = None
    platform_video_id: str | None = None
    published_at: Instant | None = None
    job_id: str | None = None
    job_status: str | None = None
    expected_duration: float | None = None
    actual_duration: float | None = None
    has_screenshot: bool = False


class Batch(BaseModel):
    id: UUID
    created_at: Instant
    items: list[Item]


class Center(BaseModel):
    sources: list[Source]
    plans: list[Plan]
    batches: list[Batch]
