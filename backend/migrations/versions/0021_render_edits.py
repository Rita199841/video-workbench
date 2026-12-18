"""Version-bound timeline drafts and local picture receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0021_render_edits"
down_revision = "0020_orchestrator_runtime"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "render_edits",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("render_id", sa.Uuid(), nullable=False),
        sa.Column("output_version_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("comment_id", sa.Uuid(), sa.ForeignKey("render_reviews.id"), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("sample", sa.JSON()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("render_id", "request_key", name="uq_render_edit_request"),
        sa.ForeignKeyConstraint(
            ["render_id", "output_version_id"],
            ["render_runs.id", "render_runs.output_version_id"],
            name="fk_edit_render_output",
        ),
        sa.CheckConstraint(
            "status IN ('queued','running','ready','failed')", name="ck_edit_status"
        ),
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM render_edits) THEN
                RAISE EXCEPTION 'Timeline drafts present. Downgrade refused.';
            END IF;
        END $$
    """)
    op.drop_table("render_edits")
