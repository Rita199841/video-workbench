"""Persist authorized storyboard runs and immutable script versions."""

import sqlalchemy as sa
from alembic import op

revision = "0006_storyboard"
down_revision = "0005_video_analysis"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "storyboard_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column(
            "analysis_id", sa.Uuid(), sa.ForeignKey("video_analysis_runs.id"), nullable=False
        ),
        sa.Column("brief", sa.JSON(), nullable=False),
        sa.Column("asset_version_ids", sa.JSON(), nullable=False),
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
    for field in ("analysis_id", "status"):
        op.create_index("ix_storyboard_runs_" + field, "storyboard_runs", [field])
    op.create_table(
        "script_versions",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("storyboard_runs.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("shots", sa.JSON(), nullable=False),
        sa.Column("issues", sa.JSON(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("run_id", "version"),
        sa.UniqueConstraint("run_id", "request_key"),
        sa.CheckConstraint("version > 0"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE storyboard_runs, script_versions IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM storyboard_runs) THEN
                RAISE EXCEPTION 'Restore a matched backup instead of dropping storyboard history';
            END IF;
        END $$;
    """)
    op.drop_table("script_versions")
    op.drop_table("storyboard_runs")
