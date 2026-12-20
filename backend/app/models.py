from datetime import UTC, date, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


def now() -> datetime:
    return datetime.now(UTC)


class Identity:
    id: Mapped[UUID] = mapped_column(primary_key=True, default=uuid4)


class User(Identity, Base):
    __tablename__ = "users"
    username: Mapped[str] = mapped_column(unique=True)
    password_hash: Mapped[str]
    active: Mapped[bool] = mapped_column(default=True)


class LoginSession(Base):
    __tablename__ = "sessions"
    digest: Mapped[str] = mapped_column(primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


PACK_JSON = JSON().with_variant(JSONB(), "postgresql")


class Project(Identity, Base):
    __tablename__ = "projects"
    name: Mapped[str]
    owner_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    product: Mapped[str]
    claims: Mapped[list[str]] = mapped_column(JSON)
    forbidden: Mapped[list[str]] = mapped_column(JSON)
    pack_config: Mapped[dict] = mapped_column(PACK_JSON, default=dict, server_default="{}")

    @property
    def banned_words(self) -> list[str]:
        return list(dict.fromkeys([*self.forbidden, *self.pack_config.get("banned_words", [])]))

    @property
    def conflicting_terms(self) -> list[str]:
        return self.pack_config.get("conflicting_terms", [])


class Member(Base):
    __tablename__ = "project_members"
    __table_args__ = (CheckConstraint("role in ('member','editor','admin')"),)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    user_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"), primary_key=True, index=True)
    role: Mapped[str]


class Budget(Base):
    __tablename__ = "cost_budgets"
    __table_args__ = (CheckConstraint("limit_cents >= 0"),)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), primary_key=True)
    limit_cents: Mapped[int] = mapped_column(BigInteger, default=0)


class Reservation(Identity, Base):
    __tablename__ = "cost_reservations"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key"),
        CheckConstraint("amount_cents > 0"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    request_key: Mapped[str]
    amount_cents: Mapped[int] = mapped_column(BigInteger)
    released: Mapped[bool] = mapped_column(default=False)


class CostEntry(Identity, Base):
    __tablename__ = "cost_entries"
    __table_args__ = (
        UniqueConstraint("project_id", "event_key"),
        CheckConstraint("amount_cents IS NULL OR amount_cents >= 0"),
        CheckConstraint(
            "NOT estimated OR (amount_cents IS NOT NULL AND run_kind IS NOT NULL)",
            name="ck_cost_estimate",
        ),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    event_key: Mapped[str]
    tool: Mapped[str]
    evidence: Mapped[str]
    run_kind: Mapped[str | None]
    estimated: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    reported_cents: Mapped[int | None] = mapped_column(BigInteger)
    revision: Mapped[int] = mapped_column(default=0)
    amount_cents: Mapped[int | None] = mapped_column(BigInteger)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class Upload(Identity, Base):
    __tablename__ = "uploads"
    product_code: Mapped[str] = mapped_column(String(64), default="common", server_default="common")
    category_code: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    creator_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    name: Mapped[str]
    scope: Mapped[str]
    reference_url: Mapped[str | None]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    sha256: Mapped[str | None]
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class Asset(Identity, Base):
    __tablename__ = "assets"
    product_code: Mapped[str] = mapped_column(String(64), default="common", server_default="common")
    category_code: Mapped[str | None] = mapped_column(String(64))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    name: Mapped[str]
    creator_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    scope: Mapped[str]
    reference_url: Mapped[str | None]


class AssetVersion(Identity, Base):
    __tablename__ = "asset_versions"
    asset_id: Mapped[UUID] = mapped_column(ForeignKey("assets.id"), index=True)
    upload_id: Mapped[UUID] = mapped_column(ForeignKey("uploads.id"), unique=True)
    storage_key: Mapped[str] = mapped_column(unique=True)
    dhash: Mapped[str | None] = mapped_column(String(16), index=True)
    proxy_720: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    sha256: Mapped[str]
    size_bytes: Mapped[int] = mapped_column(BigInteger)
    duration_ms: Mapped[int]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResearchItem(Identity, Base):
    __tablename__ = "research_items"
    __table_args__ = (
        CheckConstraint(
            "source_type IN ('manual_url','viral_pool')", name="ck_research_source_type"
        ),
        Index("ix_research_source_key", "project_id", "source_key"),
    )
    source_type: Mapped[str] = mapped_column(default="manual_url", server_default="manual_url")
    source_key: Mapped[str]
    metrics_json: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    evidence_id: Mapped[str | None]
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    source_url: Mapped[str]
    asset_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("asset_versions.id"), unique=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ResearchVersion(Identity, Base):
    __tablename__ = "research_versions"
    __table_args__ = (
        UniqueConstraint("item_id", "version"),
        UniqueConstraint("item_id", "request_key"),
        CheckConstraint("version > 0"),
    )
    item_id: Mapped[UUID] = mapped_column(ForeignKey("research_items.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    asset_version_id: Mapped[UUID] = mapped_column(ForeignKey("asset_versions.id"))
    version: Mapped[int]
    request_key: Mapped[UUID]
    segments: Mapped[list[dict]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TrackARun(Identity, Base):
    """One immutable preflight. The optional handoff is recorded once and audited separately."""

    __tablename__ = "track_a_runs"
    mix_policy: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    __table_args__ = (
        UniqueConstraint("item_id", "request_key"),
        UniqueConstraint("item_id", "version"),
        CheckConstraint("version > 0 AND code IN (0, 3)"),
        CheckConstraint("route IS NULL OR route = 'B' OR (route = 'A' AND code = 0)"),
    )
    item_id: Mapped[UUID] = mapped_column(ForeignKey("research_items.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    asset_version_id: Mapped[UUID] = mapped_column(ForeignKey("asset_versions.id"))
    version: Mapped[int]
    request_key: Mapped[UUID]
    engine: Mapped[str]
    input_hash: Mapped[str]
    media_hash: Mapped[str]
    inventory: Mapped[list[dict]] = mapped_column(JSON)
    segments: Mapped[list[dict]] = mapped_column(JSON)
    code: Mapped[int]
    route: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TrackAMix(Identity, Base):
    """A confirmed cut and its independent preview. Versions never overwrite earlier cuts."""

    __tablename__ = "track_a_mixes"
    synthesis_mode: Mapped[str | None] = mapped_column(String(32))
    voice_source: Mapped[str | None] = mapped_column(String(32))
    product_code: Mapped[str | None] = mapped_column(String(64))
    __table_args__ = (
        UniqueConstraint("run_id", "version"),
        UniqueConstraint("id", "output_version_id", name="uq_mix_output_pair"),
        Index("uq_mix_project_combo", "project_id", "combo_fingerprint", unique=True),
        Index(
            "uq_mix_selected",
            "run_id",
            unique=True,
            postgresql_where=text("selected"),
            sqlite_where=text("selected"),
        ),
        CheckConstraint(
            "review_decision IS NULL OR (output_version_id IS NOT NULL AND "
            "review_decision IN ('approved','changes_requested'))",
            name="ck_mix_decision",
        ),
        CheckConstraint(
            "NOT selected OR (review_decision IS NOT NULL AND review_decision = 'approved')",
            name="ck_mix_selected",
        ),
        UniqueConstraint("run_id", "request_key"),
        CheckConstraint("version > 0 AND frame_count > 0"),
        CheckConstraint("status IN ('queued', 'running', 'waiting_review', 'failed')"),
        CheckConstraint("(status = 'waiting_review') = (output_version_id IS NOT NULL)"),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey("track_a_runs.id"))
    daily_batch_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("daily_automation_batches.id", name="fk_mix_daily_batch"), index=True
    )
    combo_fingerprint: Mapped[str | None] = mapped_column(String(64))
    daily_batch: Mapped["DailyAutomationBatch | None"] = relationship(viewonly=True)

    @property
    def generated_bed(self) -> bool:
        return self.voice_source == "ugc_bed" or bool(
            self.daily_batch_id
            and self.daily_batch
            and self.daily_batch.summary_json.get("mix_audio_mode") == "ugc_bed"
        )

    parent_mix_id: Mapped[UUID | None] = mapped_column(ForeignKey("track_a_mixes.id"), index=True)
    review_decision: Mapped[str | None]
    selected: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    version: Mapped[int]
    request_key: Mapped[UUID]
    input_hash: Mapped[str]
    shots: Mapped[list[dict]] = mapped_column(JSON)
    audio_version_id: Mapped[UUID | None] = mapped_column(ForeignKey("asset_versions.id"))
    audio_rights: Mapped[str | None]
    frame_count: Mapped[int]
    status: Mapped[str] = mapped_column(index=True)
    error: Mapped[str | None]
    output_version_id: Mapped[UUID | None] = mapped_column(unique=True)
    actual_frames: Mapped[list[int]] = mapped_column(JSON, default=list)
    mp4_size: Mapped[int | None] = mapped_column(BigInteger)
    mp4_sha256: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuditEvent(Identity, Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        UniqueConstraint("target_id", "action", "request_key", name="uq_review_event"),
    )
    request_key: Mapped[str | None]
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    action: Mapped[str]
    target_id: Mapped[UUID]
    details: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PaidAttempt(Identity):
    """One project reservation and, after dispatch, at most one charge."""

    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[UUID]
    skill_version: Mapped[str]
    provider: Mapped[str]
    model: Mapped[str]
    reserve_cents: Mapped[int] = mapped_column(BigInteger)
    reservation_id: Mapped[UUID] = mapped_column(ForeignKey("cost_reservations.id"), unique=True)
    charge_id: Mapped[UUID | None] = mapped_column(ForeignKey("cost_entries.id"), unique=True)
    status: Mapped[str] = mapped_column(index=True)
    error: Mapped[str | None]
    usage: Mapped[dict] = mapped_column(JSON, default=dict)
    confirmed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AnalysisRun(PaidAttempt, Base):
    """One permission to send one exact video. Keep received and approved reports separate."""

    __tablename__ = "video_analysis_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key"),
        CheckConstraint("reserve_cents > 0"),
        CheckConstraint(
            "status IN ('queued','running','waiting_review','confirmed',"
            "'failed','needs_reconciliation')"
        ),
    )
    item_id: Mapped[UUID] = mapped_column(ForeignKey("research_items.id"), index=True)
    asset_version_id: Mapped[UUID] = mapped_column(ForeignKey("asset_versions.id"))
    asset_sha256: Mapped[str]
    report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    confirmed_report: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class StoryboardRun(PaidAttempt, Base):
    __tablename__ = "storyboard_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key"),
        CheckConstraint("reserve_cents > 0"),
        CheckConstraint(
            "status IN ('queued','running','waiting_review','confirmed',"
            "'failed','needs_reconciliation')"
        ),
    )
    analysis_id: Mapped[UUID] = mapped_column(ForeignKey("video_analysis_runs.id"), index=True)
    brief: Mapped[dict] = mapped_column(JSON)
    asset_version_ids: Mapped[list[str]] = mapped_column(JSON)


class ScriptVersion(Identity, Base):
    """Append only. Confirmation freezes the last version under the run lock."""

    __tablename__ = "script_versions"
    __table_args__ = (
        UniqueConstraint("run_id", "version"),
        UniqueConstraint("run_id", "request_key"),
        CheckConstraint("version > 0"),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey("storyboard_runs.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[UUID] = mapped_column()
    version: Mapped[int]
    shots: Mapped[list[dict]] = mapped_column(JSON)
    issues: Mapped[list[str]] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RenderRun(Identity, Base):
    """One local attempt. A completed attempt owns one immutable review delivery."""

    __tablename__ = "render_runs"
    __table_args__ = (
        UniqueConstraint("id", "output_version_id", name="uq_render_output_pair"),
        UniqueConstraint("storyboard_id", "request_key"),
        CheckConstraint(
            "(parent_render_id IS NULL AND root_delivery_task_id = id AND delivery_version = 1) OR "
            "(parent_render_id IS NOT NULL AND root_delivery_task_id <> id "
            "AND delivery_version > 1)",
            name="ck_render_lineage",
        ),
        CheckConstraint(
            "review_decision IS NULL OR (output_version_id IS NOT NULL AND "
            "review_decision IN ('approved','changes_requested'))",
            name="ck_render_decision",
        ),
        CheckConstraint("status IN ('queued','running','waiting_review','failed')"),
        CheckConstraint("frame_count > 0 AND duration_ms > 0"),
        CheckConstraint("(status = 'waiting_review') = (output_version_id IS NOT NULL)"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    storyboard_id: Mapped[UUID] = mapped_column(ForeignKey("storyboard_runs.id"), index=True)
    script_version_id: Mapped[UUID] = mapped_column(ForeignKey("script_versions.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[UUID]
    status: Mapped[str] = mapped_column(index=True)
    error: Mapped[str | None]
    duration_ms: Mapped[int]
    frame_count: Mapped[int]
    inputs: Mapped[dict] = mapped_column(JSON)
    output_version_id: Mapped[UUID | None] = mapped_column(unique=True)
    artifacts: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    elapsed_ms: Mapped[int | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    root_delivery_task_id: Mapped[UUID] = mapped_column(ForeignKey("render_runs.id"))
    parent_render_id: Mapped[UUID | None] = mapped_column(ForeignKey("render_runs.id"), index=True)
    delivery_version: Mapped[int] = mapped_column(default=1, server_default="1")
    review_decision: Mapped[str | None]
    selected_output_version_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("render_runs.output_version_id")
    )


class RenderReview(Identity, Base):
    """Append-only comments and decisions against the exact bytes reviewed."""

    __tablename__ = "render_reviews"
    __table_args__ = (
        UniqueConstraint("render_id", "request_key"),
        UniqueConstraint("mix_id", "request_key", name="uq_mix_review_request"),
        CheckConstraint("(render_id IS NULL) <> (mix_id IS NULL)", name="ck_review_one_source"),
        ForeignKeyConstraint(
            ["render_id", "output_version_id"],
            ["render_runs.id", "render_runs.output_version_id"],
            name="fk_review_render_output",
        ),
        ForeignKeyConstraint(
            ["mix_id", "output_version_id"],
            ["track_a_mixes.id", "track_a_mixes.output_version_id"],
            name="fk_review_mix_output",
        ),
        CheckConstraint("action IN ('comment','approved','changes_requested')"),
    )
    render_id: Mapped[UUID | None] = mapped_column(ForeignKey("render_runs.id"))
    mix_id: Mapped[UUID | None]
    output_version_id: Mapped[UUID]
    end_ms: Mapped[int | None]
    review_context: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_key: Mapped[UUID]
    action: Mapped[str]
    message: Mapped[str]
    at_ms: Mapped[int | None]
    shot_number: Mapped[int | None]
    carried_from_id: Mapped[UUID | None] = mapped_column(ForeignKey("render_reviews.id"))
    severity: Mapped[str | None]
    exception_reason: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class RenderEdit(Identity, Base):
    """Append-only timeline proposal. Only the sample worker updates status and receipt."""

    __tablename__ = "render_edits"
    __table_args__ = (
        UniqueConstraint("render_id", "request_key", name="uq_render_edit_request"),
        ForeignKeyConstraint(
            ["render_id", "output_version_id"],
            ["render_runs.id", "render_runs.output_version_id"],
            name="fk_edit_render_output",
        ),
        CheckConstraint("status IN ('queued','running','ready','failed')", name="ck_edit_status"),
    )
    render_id: Mapped[UUID]
    output_version_id: Mapped[UUID]
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    comment_id: Mapped[UUID] = mapped_column(ForeignKey("render_reviews.id"))
    request_key: Mapped[UUID]
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str]
    sample: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class TitleBatch(Identity, Base):
    """Idempotent project import. The original CSV never leaves the request."""

    __tablename__ = "title_batches"
    __table_args__ = (UniqueConstraint("project_id", "fingerprint"),)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    kind: Mapped[str]
    fingerprint: Mapped[str]
    generation: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TitleResource(Identity, Base):
    """One source work, pattern or tag. Preserve the partner fields, including missing metrics."""

    __tablename__ = "title_resources"
    __table_args__ = (
        UniqueConstraint("batch_id", "external_id"),
        Index("ix_title_library", "project_id", "kind", "product_id"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("title_batches.id"))
    kind: Mapped[str]
    external_id: Mapped[str]
    product_id: Mapped[str]
    normalized: Mapped[str]
    search_text: Mapped[str]
    family: Mapped[str | None]
    fields: Mapped[dict] = mapped_column(JSON)


class TitleCandidate(Identity, Base):
    """Only status changes in place. Rewrites create another output-bound row."""

    __tablename__ = "title_candidates"
    __table_args__ = (
        CheckConstraint("(mix_id IS NULL) <> (render_id IS NULL)", name="ck_title_source"),
        ForeignKeyConstraint(
            ["mix_id", "output_version_id"],
            ["track_a_mixes.id", "track_a_mixes.output_version_id"],
            name="fk_title_mix",
        ),
        ForeignKeyConstraint(
            ["render_id", "output_version_id"],
            ["render_runs.id", "render_runs.output_version_id"],
            name="fk_title_render",
        ),
        CheckConstraint(
            "version > 0 AND status IN ('active','selected','archived','superseded')",
            name="ck_title_state",
        ),
        Index(
            "uq_title_selected",
            "output_version_id",
            unique=True,
            postgresql_where=text("status = 'selected'"),
            sqlite_where=text("status = 'selected'"),
        ),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    mix_id: Mapped[UUID | None]
    render_id: Mapped[UUID | None]
    output_version_id: Mapped[UUID] = mapped_column(index=True)
    batch_id: Mapped[UUID | None] = mapped_column(ForeignKey("title_batches.id"))
    edit_id: Mapped[str] = mapped_column(default="")
    title_id: Mapped[str] = mapped_column(default="")
    reference_id: Mapped[UUID | None] = mapped_column(ForeignKey("title_resources.id"))
    previous_id: Mapped[UUID | None] = mapped_column(ForeignKey("title_candidates.id"), unique=True)
    version: Mapped[int] = mapped_column(default=1)
    source: Mapped[str]
    title: Mapped[str]
    normalized: Mapped[str]
    hook_family: Mapped[str]
    hashtags: Mapped[list[str]] = mapped_column(JSON)
    note: Mapped[str] = mapped_column(default="")
    evidence: Mapped[str] = mapped_column(default="")
    reason: Mapped[str] = mapped_column(default="")
    generation: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    status: Mapped[str] = mapped_column(default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TitleRewrite(PaidAttempt, Base):
    """A single approved text request. The original candidate remains immutable."""

    __tablename__ = "title_rewrites"
    __table_args__ = (UniqueConstraint("project_id", "request_key", name="uq_rewrite_request"),)
    candidate_id: Mapped[UUID] = mapped_column(ForeignKey("title_candidates.id"), index=True)
    result_candidate_id: Mapped[UUID | None] = mapped_column(
        ForeignKey("title_candidates.id"), unique=True
    )
    direction: Mapped[str]
    digest: Mapped[str]
    context: Mapped[dict] = mapped_column(JSON)
    text: Mapped[str | None]


class PublishPlan(Identity, Base):
    """Each revision freezes an account-specific copy, schedule and exact G2 source."""

    __tablename__ = "publish_plans"
    __table_args__ = (
        UniqueConstraint("root_id", "version", name="uq_publish_revision"),
        CheckConstraint("version > 0", name="ck_publish_version"),
        Index(
            "uq_publish_account",
            "output_version_id",
            "account_key",
            unique=True,
            postgresql_where=text("superseded_at IS NULL"),
            sqlite_where=text("superseded_at IS NULL"),
        ),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    root_id: Mapped[UUID]
    previous_id: Mapped[UUID | None] = mapped_column(ForeignKey("publish_plans.id"), unique=True)
    version: Mapped[int]
    candidate_id: Mapped[UUID] = mapped_column(ForeignKey("title_candidates.id"))
    output_version_id: Mapped[UUID]
    account_key: Mapped[str]
    video_storage_key: Mapped[str]
    snapshot: Mapped[dict] = mapped_column(JSON)
    digest: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    confirmed_by: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    checks: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PublishBatch(Identity, Base):
    __tablename__ = "publish_batches"
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class PublishAttempt(Identity, Base):
    """Immutable plan binding plus the latest handoff and manual publication state."""

    __tablename__ = "publish_attempts"
    __table_args__ = (
        UniqueConstraint("batch_id", "row", name="uq_publish_row"),
        UniqueConstraint("batch_id", "plan_id", name="uq_publish_batch_plan"),
        CheckConstraint(
            "status IN ('exported','simulated','failed','needs_review',"
            "'confirmed_sent','retry_allowed','push_queued','pushing','draft_saved')",
            name="ck_publish_attempt",
        ),
        CheckConstraint(
            "delivery_channel IN ('offline_zip','draftpilot')", name="ck_publish_channel"
        ),
    )
    batch_id: Mapped[UUID] = mapped_column(ForeignKey("publish_batches.id"))
    plan_id: Mapped[UUID] = mapped_column(ForeignKey("publish_plans.id"), index=True)
    row: Mapped[int]
    status: Mapped[str] = mapped_column(default="exported")
    delivery_channel: Mapped[str] = mapped_column(
        default="offline_zip", server_default="offline_zip"
    )
    device_key: Mapped[str | None]
    published_url: Mapped[str | None]
    platform_video_id: Mapped[str | None]
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class DraftPilotJob(Identity, Base):
    __tablename__ = "draftpilot_jobs"
    __table_args__ = (
        CheckConstraint(
            "status IN ('queued','running','success','failed','needs_review')",
            name="ck_draftpilot_job",
        ),
        Index(
            "uq_draftpilot_running",
            "device_key",
            unique=True,
            postgresql_where=text("status = 'running'"),
            sqlite_where=text("status = 'running'"),
        ),
        Index("ix_draftpilot_queue", "device_key", "status", "created_at"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("publish_attempts.id"), unique=True)
    device_key: Mapped[str]
    job_id: Mapped[str] = mapped_column(unique=True)
    status: Mapped[str] = mapped_column(default="queued")
    expected_duration: Mapped[float | None]
    actual_duration: Mapped[float | None]
    screenshot_storage_key: Mapped[str | None]
    error: Mapped[str] = mapped_column(default="", server_default="")
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PublishReceipt(Identity, Base):
    __tablename__ = "publish_receipts"
    attempt_id: Mapped[UUID] = mapped_column(ForeignKey("publish_attempts.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    reported: Mapped[dict] = mapped_column(JSON)
    reason: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class OrchestratorRun(Identity, Base):
    __tablename__ = "orchestrator_runs"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key", name="uq_orchestrator_request"),
        CheckConstraint(
            "status IN ('planned','running','waiting_gate','completed','failed','cancelled')",
            name="ck_orchestrator_run_status",
        ),
    )
    request_key: Mapped[str | None]
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    goal: Mapped[str]
    status: Mapped[str]
    current_gate: Mapped[str | None]
    pack_snapshot: Mapped[dict] = mapped_column(PACK_JSON, default=dict)
    context_json: Mapped[dict] = mapped_column(PACK_JSON, default=dict)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class OrchestratorStep(Identity, Base):
    __tablename__ = "orchestrator_steps"
    __table_args__ = (
        UniqueConstraint("run_id", "step_key", name="uq_orchestrator_step_key"),
        CheckConstraint("executor_type IN ('skill','api')", name="ck_orchestrator_executor"),
        CheckConstraint("cost_cents >= 0", name="ck_orchestrator_cost"),
        CheckConstraint(
            "status IN ('pending','queued','running','waiting_gate',"
            "'completed','failed','skipped')",
            name="ck_orchestrator_step_status",
        ),
    )
    run_id: Mapped[UUID] = mapped_column(ForeignKey("orchestrator_runs.id"))
    step_key: Mapped[str]
    executor_type: Mapped[str]
    executor_name: Mapped[str]
    status: Mapped[str]
    input_ref: Mapped[str | None]
    output_ref: Mapped[str | None]
    cost_cents: Mapped[int | None] = mapped_column(BigInteger)
    error_message: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class PlannerAttempt(PaidAttempt, Base):
    """One authorized planner request. Settlement uses the same ledger as other providers."""

    __tablename__ = "orchestrator_planner_attempts"
    __table_args__ = (
        UniqueConstraint("project_id", "request_key", name="uq_planner_request"),
        CheckConstraint("reserve_cents > 0", name="ck_planner_reserve"),
        CheckConstraint(
            "step_id IS NOT NULL OR skill_version = 'agent-chat@1'", name="ck_planner_origin"
        ),
    )
    step_id: Mapped[UUID | None] = mapped_column(ForeignKey("orchestrator_steps.id"), unique=True)
    payload: Mapped[dict] = mapped_column(JSON)
    result: Mapped[dict | None] = mapped_column(JSON(none_as_null=True))


class DailyAutomationBatch(Identity, Base):
    __tablename__ = "daily_automation_batches"
    __table_args__ = (
        UniqueConstraint("project_id", "batch_date", "slot_index", name="uq_daily_batch"),
        CheckConstraint("slot_index >= 1", name="ck_daily_slot"),
        CheckConstraint("trigger_mode in ('scheduled','manual')", name="ck_daily_trigger"),
        CheckConstraint(
            "status in ('queued','running','ready_for_review','degraded_ready','skipped','failed')",
            name="ck_daily_status",
        ),
        CheckConstraint(
            "acquisition_status in ('sorftime_mcp','fallback_existing','skipped','failed')",
            name="ck_daily_acquisition",
        ),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"))
    batch_date: Mapped[date]
    slot_index: Mapped[int] = mapped_column(default=1, server_default="1")
    trigger_mode: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    acquisition_status: Mapped[str] = mapped_column(default="skipped")
    fetched_count: Mapped[int] = mapped_column(default=0)
    new_research_count: Mapped[int] = mapped_column(default=0)
    proxies_queued: Mapped[int] = mapped_column(default=0)
    runs_created: Mapped[int] = mapped_column(default=0)
    summary_json: Mapped[dict] = mapped_column(PACK_JSON, default=dict)
    actor_id: Mapped[UUID | None] = mapped_column(ForeignKey("users.id"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class OrchestratorSession(Identity, Base):
    __tablename__ = "orchestrator_sessions"
    __table_args__ = (
        CheckConstraint("brain_mode IN ('local','swanyo')", name="ck_session_brain"),
        CheckConstraint("status IN ('active','archived')", name="ck_session_status"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    title: Mapped[str] = mapped_column(default="新对话", server_default="新对话")
    brain_mode: Mapped[str] = mapped_column(default="local", server_default="local")
    active_run_id: Mapped[UUID | None] = mapped_column(ForeignKey("orchestrator_runs.id"))
    rolling_summary: Mapped[str] = mapped_column(Text, default="", server_default="")
    status: Mapped[str] = mapped_column(default="active", server_default="active")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class OrchestratorMessage(Identity, Base):
    __tablename__ = "orchestrator_messages"
    __table_args__ = (
        UniqueConstraint("session_id", "seq", name="uq_agent_seq"),
        CheckConstraint("role IN ('user','assistant','system_event')", name="ck_message_role"),
        Index(
            "uq_agent_request",
            "session_id",
            "request_key",
            unique=True,
            postgresql_where=text("request_key IS NOT NULL"),
            sqlite_where=text("request_key IS NOT NULL"),
        ),
    )
    session_id: Mapped[UUID] = mapped_column(ForeignKey("orchestrator_sessions.id"), index=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    seq: Mapped[int]
    role: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    brain_used: Mapped[str] = mapped_column(default="local", server_default="local")
    tool_trace_json: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    action_cards_json: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    linked_run_id: Mapped[UUID | None]
    cost_cents: Mapped[int | None]
    request_key: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class ProjectMemory(Identity, Base):
    __tablename__ = "project_memories"
    __table_args__ = (
        CheckConstraint(
            "category IN ('preference','avoid','audience','workflow','retro')",
            name="ck_memory_category",
        ),
        CheckConstraint(
            "source IN ('user_manual','agent_proposed','gate_feedback','imported')",
            name="ck_memory_source",
        ),
        CheckConstraint("status IN ('proposed','active','archived')", name="ck_memory_status"),
        CheckConstraint(
            "length(title) BETWEEN 1 AND 120 AND length(content) BETWEEN 1 AND 2000",
            name="ck_memory_length",
        ),
        Index("ix_memory_context", "project_id", "status", "pinned", "updated_at"),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    created_by: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    category: Mapped[str]
    title: Mapped[str]
    content: Mapped[str] = mapped_column(Text)
    source: Mapped[str]
    status: Mapped[str] = mapped_column(default="active", server_default="active")
    pinned: Mapped[bool] = mapped_column(default=False, server_default=text("false"))
    source_session_id: Mapped[UUID | None] = mapped_column(ForeignKey("orchestrator_sessions.id"))
    source_message_id: Mapped[UUID | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)


class TtsSnapshot(Identity, Base):
    __tablename__ = "tts_snapshots"
    __table_args__ = (UniqueConstraint("project_id", "raw_sha256", name="uq_tts_snapshot_hash"),)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    shop_label: Mapped[str] = mapped_column(String(120))
    market: Mapped[str] = mapped_column(String(16))
    currency: Mapped[str] = mapped_column(String(8))
    timezone: Mapped[str] = mapped_column(String(64))
    date_start: Mapped[date]
    date_end: Mapped[date]
    raw_sha256: Mapped[str] = mapped_column(String(64))
    total_count: Mapped[int | None]
    loaded_count: Mapped[int]
    has_more: Mapped[bool]
    detail_status_json: Mapped[dict] = mapped_column(JSON)
    summary_json: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)


class TtsVideoObservation(Identity, Base):
    __tablename__ = "tts_video_observations"
    __table_args__ = (UniqueConstraint("snapshot_id", "video_id", name="uq_tts_snapshot_video"),)
    snapshot_id: Mapped[UUID] = mapped_column(ForeignKey("tts_snapshots.id"), index=True)
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    video_id: Mapped[str] = mapped_column(String(32))
    video_title: Mapped[str | None] = mapped_column(Text)
    publish_time: Mapped[str | None]
    author_id: Mapped[str | None]
    author_name: Mapped[str | None]
    category: Mapped[str | None] = mapped_column(String(128))
    product_ids_json: Mapped[list] = mapped_column(JSON)
    duration: Mapped[int | None]
    views: Mapped[int | None] = mapped_column(BigInteger)
    likes: Mapped[int | None] = mapped_column(BigInteger)
    comments: Mapped[int | None] = mapped_column(BigInteger)
    shares: Mapped[int | None] = mapped_column(BigInteger)
    product_impressions: Mapped[int | None] = mapped_column(BigInteger)
    product_clicks: Mapped[int | None] = mapped_column(BigInteger)
    sku_orders: Mapped[int | None] = mapped_column(BigInteger)
    items_sold: Mapped[int | None] = mapped_column(BigInteger)
    gmv_str: Mapped[str | None]
    indirect_gmv_str: Mapped[str | None]
    attributed_gmv_str: Mapped[str | None]
    gpm_str: Mapped[str | None]
    ctr_str: Mapped[str | None]
    ctor_str: Mapped[str | None]
    video_finish_rate_str: Mapped[str | None]
    engagement_rate_str: Mapped[str | None]
    detail_status: Mapped[str]
    evidence_id: Mapped[str]
    rights_status: Mapped[str] = mapped_column(default="UNKNOWN", server_default="UNKNOWN")
    media_reuse_status: Mapped[str] = mapped_column(default="UNKNOWN", server_default="UNKNOWN")


class ResearchDownload(Identity, Base):
    __tablename__ = "research_downloads"
    __table_args__ = (
        UniqueConstraint("project_id", "request_id", name="uq_download_request"),
        CheckConstraint(
            "status in ('queued','running','succeeded','failed')", name="ck_download_status"
        ),
    )
    project_id: Mapped[UUID] = mapped_column(ForeignKey("projects.id"), index=True)
    actor_id: Mapped[UUID] = mapped_column(ForeignKey("users.id"))
    request_id: Mapped[UUID]
    requested_item_id: Mapped[UUID | None] = mapped_column(ForeignKey("research_items.id"))
    source_url: Mapped[str]
    status: Mapped[str] = mapped_column(default="queued")
    asset_id: Mapped[UUID | None] = mapped_column(ForeignKey("assets.id"))
    research_item_id: Mapped[UUID | None] = mapped_column(ForeignKey("research_items.id"))
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now, onupdate=now)
