"""Project configuration, source identity, manual settlement and read-only orchestration."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0016_phase1_foundation"
down_revision = "0015_publishing"
branch_labels = None
depends_on = None

OLD = "'exported','simulated','failed','needs_review'"
NEW = OLD + ",'confirmed_sent','retry_allowed'"


def attempt_states(choices):
    op.drop_constraint("ck_publish_attempt", "publish_attempts", type_="check")
    op.create_check_constraint("ck_publish_attempt", "publish_attempts", f"status IN ({choices})")


def identity():
    return (
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )


def upgrade():
    op.add_column(
        "projects", sa.Column("pack_config", JSONB(), server_default="{}", nullable=False)
    )
    op.add_column(
        "research_items",
        sa.Column("source_type", sa.String(), server_default="manual_url", nullable=False),
    )
    op.create_check_constraint(
        "ck_research_source_type", "research_items", "source_type IN ('manual_url','viral_pool')"
    )
    op.add_column("research_items", sa.Column("source_key", sa.String()))
    # Match research.source_key on existing HttpUrl values, including in offline SQL.
    # Distinct MP4 versions and pre-existing duplicate links retain their IDs and evidence.
    op.execute("""
        WITH sources AS (
            SELECT id, split_part(source_url, '#', 1) AS url FROM research_items
        ), normalized AS (
            SELECT id, split_part(url, '?', 1) AS base,
                (SELECT string_agg(param, '&' ORDER BY split_part(param, '=', 1) COLLATE "C", n)
                 FROM unnest(string_to_array(substring(url FROM '[?](.*)$'), '&'))
                      WITH ORDINALITY AS q(param,n)
                 WHERE param <> '' AND lower(left(param,4)) <> 'utm_') AS query
            FROM sources
        )
        UPDATE research_items AS item SET source_key =
          encode(sha256(convert_to(base || coalesce('?' || query, ''), 'UTF8')), 'hex')
        FROM normalized WHERE item.id = normalized.id
    """)
    op.alter_column("research_items", "source_key", nullable=False)
    op.create_index("ix_research_source_key", "research_items", ["project_id", "source_key"])
    attempt_states(NEW)
    op.create_table(
        "orchestrator_runs",
        *identity(),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("goal", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("current_gate", sa.String()),
        sa.Column("pack_snapshot", JSONB(), nullable=False),
        sa.Column("context_json", JSONB(), nullable=False),
        sa.Column("created_by", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
    )
    op.create_index("ix_orchestrator_runs_project_id", "orchestrator_runs", ["project_id"])
    op.create_table(
        "orchestrator_steps",
        *identity(),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("orchestrator_runs.id"), nullable=False),
        sa.Column("step_key", sa.String(), nullable=False),
        sa.Column("executor_type", sa.String(), nullable=False),
        sa.Column("executor_name", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("input_ref", sa.String()),
        sa.Column("output_ref", sa.String()),
        sa.Column("cost_cents", sa.BigInteger()),
        sa.Column("error_message", sa.String()),
        sa.UniqueConstraint("run_id", "step_key", name="uq_orchestrator_step_key"),
        sa.CheckConstraint("executor_type IN ('skill','api')", name="ck_orchestrator_executor"),
        sa.CheckConstraint("cost_cents >= 0", name="ck_orchestrator_cost"),
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM orchestrator_runs)
            OR EXISTS (SELECT FROM projects WHERE pack_config <> '{}'::jsonb)
            OR EXISTS (SELECT FROM research_items WHERE source_type <> 'manual_url')
            OR EXISTS (SELECT FROM publish_attempts
                       WHERE status IN ('confirmed_sent','retry_allowed'))
            OR EXISTS (SELECT FROM publish_receipts
                       WHERE reported->>'outcome' IN ('confirmed_sent','retry_allowed'))
            THEN RAISE EXCEPTION 'Phase 1 data present. Restore a compatible backup instead.';
            END IF;
        END $$
    """)
    op.drop_table("orchestrator_steps")
    op.drop_table("orchestrator_runs")
    attempt_states(OLD)
    op.drop_index("ix_research_source_key", table_name="research_items")
    op.drop_constraint("ck_research_source_type", "research_items", type_="check")
    op.drop_column("research_items", "source_key")
    op.drop_column("research_items", "source_type")
    op.drop_column("projects", "pack_config")
