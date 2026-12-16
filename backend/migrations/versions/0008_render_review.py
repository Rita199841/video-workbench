"""Attach review decisions and single-shot revisions to immutable render outputs."""

import sqlalchemy as sa
from alembic import op

revision = "0008_render_review"
down_revision = "0007_render"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("render_runs", sa.Column("root_delivery_task_id", sa.Uuid()))
    op.add_column("render_runs", sa.Column("parent_render_id", sa.Uuid()))
    op.add_column(
        "render_runs",
        sa.Column("delivery_version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.add_column("render_runs", sa.Column("review_decision", sa.String()))
    op.add_column("render_runs", sa.Column("selected_output_version_id", sa.Uuid()))
    op.execute("UPDATE render_runs SET root_delivery_task_id = id")
    op.alter_column("render_runs", "root_delivery_task_id", nullable=False)
    for column, target in (
        ("root_delivery_task_id", "id"),
        ("parent_render_id", "id"),
        ("selected_output_version_id", "output_version_id"),
    ):
        op.create_foreign_key(
            "fk_render_" + column, "render_runs", "render_runs", [column], [target]
        )
    op.create_index("ix_render_runs_parent_render_id", "render_runs", ["parent_render_id"])
    op.create_check_constraint(
        "ck_render_lineage",
        "render_runs",
        "(parent_render_id IS NULL AND root_delivery_task_id = id AND delivery_version = 1) OR "
        "(parent_render_id IS NOT NULL AND root_delivery_task_id <> id AND delivery_version > 1)",
    )
    op.create_check_constraint(
        "ck_render_decision",
        "render_runs",
        "review_decision IS NULL OR (output_version_id IS NOT NULL AND "
        "review_decision IN ('approved','changes_requested'))",
    )
    op.create_table(
        "render_reviews",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("render_id", sa.Uuid(), sa.ForeignKey("render_runs.id"), nullable=False),
        sa.Column(
            "output_version_id",
            sa.Uuid(),
            sa.ForeignKey("render_runs.output_version_id"),
            nullable=False,
        ),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(), nullable=False),
        sa.Column("message", sa.String(), nullable=False),
        sa.Column("at_ms", sa.Integer()),
        sa.Column("shot_number", sa.Integer()),
        sa.Column("carried_from_id", sa.Uuid(), sa.ForeignKey("render_reviews.id")),
        sa.Column("severity", sa.String()),
        sa.Column("exception_reason", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("render_id", "request_key"),
        sa.CheckConstraint("action IN ('comment','approved','changes_requested')"),
    )


def downgrade() -> None:
    op.execute("LOCK TABLE render_runs, render_reviews IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM render_reviews)
               OR EXISTS (SELECT 1 FROM render_runs WHERE parent_render_id IS NOT NULL) THEN
                RAISE EXCEPTION 'Restore a matched backup instead of dropping review history';
            END IF;
        END $$;
    """)
    op.drop_table("render_reviews")
    for constraint in ("ck_render_lineage", "ck_render_decision"):
        op.drop_constraint(constraint, "render_runs", type_="check")
    for column in (
        "selected_output_version_id",
        "review_decision",
        "delivery_version",
        "parent_render_id",
        "root_delivery_task_id",
    ):
        op.drop_column("render_runs", column)
