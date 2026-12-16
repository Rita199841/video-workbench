"""Keep immutable attribution and inventory results separate from paid analysis."""

import sqlalchemy as sa
from alembic import op

revision = "0009_track_a"
down_revision = "0008_render_review"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "track_a_runs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("item_id", sa.Uuid(), sa.ForeignKey("research_items.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column(
            "asset_version_id", sa.Uuid(), sa.ForeignKey("asset_versions.id"), nullable=False
        ),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("engine", sa.String(), nullable=False),
        sa.Column("input_hash", sa.String(), nullable=False),
        sa.Column("media_hash", sa.String(), nullable=False),
        sa.Column("inventory", sa.JSON(), nullable=False),
        sa.Column("segments", sa.JSON(), nullable=False),
        sa.Column("code", sa.Integer(), nullable=False),
        sa.Column("route", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("item_id", "request_key"),
        sa.UniqueConstraint("item_id", "version"),
        sa.CheckConstraint("version > 0 AND code IN (0, 3)"),
        sa.CheckConstraint("route IS NULL OR route = 'B' OR (route = 'A' AND code = 0)"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE track_a_runs IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM track_a_runs) THEN
                RAISE EXCEPTION 'Track A records exist. Preserve them before downgrade.';
            END IF;
        END $$;
    """)
    op.drop_table("track_a_runs")
