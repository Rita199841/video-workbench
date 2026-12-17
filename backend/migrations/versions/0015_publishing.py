"""Versioned G3 plans, local exports and append-only simulation receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0015_publishing"
down_revision = "0014_title_rewrite"
branch_labels = None
depends_on = None


def identity():
    return sa.Column("id", sa.Uuid(), primary_key=True)


def audit():
    return (
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade() -> None:
    op.create_table(
        "publish_plans",
        identity(),
        *audit(),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("root_id", sa.Uuid(), nullable=False),
        sa.Column("previous_id", sa.Uuid(), sa.ForeignKey("publish_plans.id"), unique=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("candidate_id", sa.Uuid(), sa.ForeignKey("title_candidates.id"), nullable=False),
        sa.Column("output_version_id", sa.Uuid(), nullable=False),
        sa.Column("account_key", sa.String(), nullable=False),
        sa.Column("snapshot", sa.JSON(), nullable=False),
        sa.Column("digest", sa.String(), nullable=False),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("confirmed_by", sa.Uuid(), sa.ForeignKey("users.id")),
        sa.Column("checks", sa.JSON()),
        sa.Column("superseded_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("root_id", "version", name="uq_publish_revision"),
        sa.CheckConstraint("version > 0", name="ck_publish_version"),
    )
    op.create_index("ix_publish_plans_project_id", "publish_plans", ["project_id"])
    op.create_index(
        "uq_publish_account",
        "publish_plans",
        ["output_version_id", "account_key"],
        unique=True,
        postgresql_where=sa.text("superseded_at IS NULL"),
    )
    op.create_table(
        "publish_batches",
        identity(),
        *audit(),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
    )
    op.create_index("ix_publish_batches_project_id", "publish_batches", ["project_id"])
    op.create_table(
        "publish_attempts",
        identity(),
        sa.Column("batch_id", sa.Uuid(), sa.ForeignKey("publish_batches.id"), nullable=False),
        sa.Column("plan_id", sa.Uuid(), sa.ForeignKey("publish_plans.id"), nullable=False),
        sa.Column("row", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.UniqueConstraint("batch_id", "row", name="uq_publish_row"),
        sa.UniqueConstraint("batch_id", "plan_id", name="uq_publish_batch_plan"),
        sa.CheckConstraint(
            "status IN ('exported','simulated','failed','needs_review')", name="ck_publish_attempt"
        ),
    )
    op.create_index("ix_publish_attempts_plan_id", "publish_attempts", ["plan_id"])
    op.create_table(
        "publish_receipts",
        identity(),
        *audit(),
        sa.Column("attempt_id", sa.Uuid(), sa.ForeignKey("publish_attempts.id"), nullable=False),
        sa.Column("reported", sa.JSON(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
    )
    op.create_index("ix_publish_receipts_attempt_id", "publish_receipts", ["attempt_id"])


def downgrade() -> None:
    op.execute(
        "LOCK TABLE publish_plans, publish_batches, publish_attempts, publish_receipts "
        "IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM publish_plans) OR EXISTS (SELECT 1 FROM publish_batches) THEN
                RAISE EXCEPTION 'Preserve G3 plans and export history first.';
            END IF;
        END $$;
    """)
    for name in ("publish_receipts", "publish_attempts", "publish_batches", "publish_plans"):
        op.drop_table(name)
