"""Persist authorized video-analysis requests and their human handoff."""

import sqlalchemy as sa
from alembic import op

revision = "0005_video_analysis"
down_revision = "0004_research"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "video_analysis_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("item_id", sa.Uuid(), sa.ForeignKey("research_items.id"), nullable=False),
        sa.Column(
            "asset_version_id", sa.Uuid(), sa.ForeignKey("asset_versions.id"), nullable=False
        ),
        sa.Column("asset_sha256", sa.String(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("skill_version", sa.String(), nullable=False),
        sa.Column("provider", sa.String(), nullable=False),
        sa.Column("model", sa.String(), nullable=False),
        sa.Column("reserve_cents", sa.BigInteger(), nullable=False),
        sa.Column(
            "reservation_id",
            sa.Uuid(),
            sa.ForeignKey("cost_reservations.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("charge_id", sa.Uuid(), sa.ForeignKey("cost_entries.id"), unique=True),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error", sa.String()),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("report", sa.JSON()),
        sa.Column("confirmed_report", sa.JSON()),
        sa.Column("confirmed_by", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("project_id", "request_key"),
        sa.CheckConstraint("reserve_cents > 0"),
        sa.CheckConstraint(
            "status IN ('queued','running','waiting_review','confirmed',"
            "'failed','needs_reconciliation')"
        ),
    )
    for field in ("item_id", "status"):
        op.create_index("ix_video_analysis_runs_" + field, "video_analysis_runs", [field])


def downgrade() -> None:
    # Guard offline SQL as well as online rollback. Never orphan a paid reservation.
    op.execute("LOCK TABLE video_analysis_runs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM video_analysis_runs) THEN
                RAISE EXCEPTION 'Restore a matched backup instead of dropping analysis history';
            END IF;
        END $$;
    """)
    op.drop_table("video_analysis_runs")
