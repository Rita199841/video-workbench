"""Bind an authorized text-only rewrite and its settlement to an existing candidate."""

import sqlalchemy as sa
from alembic import op

revision = "0014_title_rewrite"
down_revision = "0013_title_generation"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "title_rewrites",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), sa.ForeignKey("title_candidates.id"), nullable=False),
        sa.Column(
            "result_candidate_id", sa.Uuid(), sa.ForeignKey("title_candidates.id"), unique=True
        ),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("skill_version", sa.String(), nullable=False),
        sa.Column("direction", sa.String(), nullable=False),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("context", sa.JSON(), nullable=False),
        sa.Column("text", sa.String()),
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
        sa.UniqueConstraint("project_id", "request_key", name="uq_rewrite_request"),
    )
    op.create_index("ix_title_rewrites_candidate_id", "title_rewrites", ["candidate_id"])
    op.create_index("ix_title_rewrites_status", "title_rewrites", ["status"])


def downgrade() -> None:
    op.execute("LOCK TABLE title_rewrites IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM title_rewrites) THEN
                RAISE EXCEPTION 'Preserve title rewrite authorizations and billing records first.';
            END IF;
        END $$;
    """)
    op.drop_table("title_rewrites")
