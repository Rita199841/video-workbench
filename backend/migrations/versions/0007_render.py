"""Versioned, project-private Hypit deliveries."""

import sqlalchemy as sa
from alembic import op

revision = "0007_render"
down_revision = "0006_storyboard"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "render_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("storyboard_id", sa.Uuid(), sa.ForeignKey("storyboard_runs.id"), nullable=False),
        sa.Column(
            "script_version_id", sa.Uuid(), sa.ForeignKey("script_versions.id"), nullable=False
        ),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error", sa.String()),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("frame_count", sa.Integer(), nullable=False),
        sa.Column("inputs", sa.JSON(), nullable=False),
        sa.Column("output_version_id", sa.Uuid(), unique=True),
        sa.Column("artifacts", sa.JSON()),
        sa.Column("elapsed_ms", sa.Integer()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("storyboard_id", "request_key"),
        sa.CheckConstraint("status IN ('queued','running','waiting_review','failed')"),
        sa.CheckConstraint("frame_count > 0 AND duration_ms > 0"),
        sa.CheckConstraint("(status = 'waiting_review') = (output_version_id IS NOT NULL)"),
    )
    for name in ("project_id", "storyboard_id", "status"):
        op.create_index("ix_render_runs_" + name, "render_runs", [name])


def downgrade() -> None:
    op.execute("LOCK TABLE render_runs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM render_runs) THEN
                RAISE EXCEPTION 'Restore a matched backup instead of dropping render history';
            END IF;
        END $$;
    """)
    op.drop_table("render_runs")
