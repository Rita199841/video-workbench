"""Daily preparation. Keep existing render drafts on the linear migration chain."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0022_daily_automation"
down_revision = "0021_render_edits"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "daily_automation_batches",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("batch_date", sa.Date(), nullable=False),
        sa.Column("slot_index", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("trigger_mode", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("acquisition_status", sa.String(), nullable=False),
        *(
            sa.Column(k, sa.Integer(), nullable=False)
            for k in ("fetched_count", "new_research_count", "proxies_queued", "runs_created")
        ),
        sa.Column("summary_json", sa.JSON().with_variant(JSONB(), "postgresql"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "batch_date", "slot_index", name="uq_daily_batch"),
        sa.CheckConstraint("slot_index >= 1", name="ck_daily_slot"),
        sa.CheckConstraint("trigger_mode in ('scheduled','manual')", name="ck_daily_trigger"),
        sa.CheckConstraint(
            "status in ('queued','running','ready_for_review','degraded_ready','skipped','failed')",
            name="ck_daily_status",
        ),
        sa.CheckConstraint(
            "acquisition_status in ('sorftime_mcp','fallback_existing','skipped','failed')",
            name="ck_daily_acquisition",
        ),
    )


def downgrade():
    # Reject data loss in online and offline PostgreSQL migrations.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT 1 FROM daily_automation_batches) THEN
                RAISE EXCEPTION 'Daily batches present. Downgrade refused.';
            END IF;
        END $$
    """)
    op.drop_table("daily_automation_batches")
