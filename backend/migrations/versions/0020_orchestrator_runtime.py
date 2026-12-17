"""Enable idempotent orchestration and registered planner receipts."""

import sqlalchemy as sa
from alembic import op

revision = "0020_orchestrator_runtime"
down_revision = "0019_large_media"
branch_labels = None
depends_on = None

ATTEMPTS = "orchestrator_planner_attempts"


def upgrade():
    op.add_column("orchestrator_runs", sa.Column("request_key", sa.String()))
    # Phase 1 allowed pending in demo runs. Null keys keep those snapshots read-only.
    op.execute("UPDATE orchestrator_runs SET status='planned' WHERE status='pending'")
    op.create_unique_constraint(
        "uq_orchestrator_request", "orchestrator_runs", ["project_id", "request_key"]
    )
    op.create_check_constraint(
        "ck_orchestrator_run_status",
        "orchestrator_runs",
        "status IN ('planned','running','waiting_gate','completed','failed','cancelled')",
    )
    op.create_check_constraint(
        "ck_orchestrator_step_status",
        "orchestrator_steps",
        "status IN ('pending','queued','running','waiting_gate','completed','failed','skipped')",
    )
    op.create_table(
        ATTEMPTS,
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column(
            "step_id",
            sa.Uuid(),
            sa.ForeignKey("orchestrator_steps.id"),
            nullable=False,
            unique=True,
        ),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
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
            unique=True,
            nullable=False,
        ),
        sa.Column("charge_id", sa.Uuid(), sa.ForeignKey("cost_entries.id"), unique=True),
        sa.Column("status", sa.String(), nullable=False, index=True),
        sa.Column("error", sa.String()),
        sa.Column("usage", sa.JSON(), nullable=False),
        sa.Column("payload", sa.JSON(), nullable=False),
        sa.Column("result", sa.JSON()),
        sa.Column("confirmed_by", sa.Uuid(), sa.ForeignKey("users.id")),
        *(
            sa.Column(name, sa.DateTime(timezone=True), nullable=name != "created_at")
            for name in ("created_at", "started_at", "confirmed_at")
        ),
        sa.UniqueConstraint("project_id", "request_key", name="uq_planner_request"),
        sa.CheckConstraint("reserve_cents > 0", name="ck_planner_reserve"),
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM orchestrator_runs WHERE request_key IS NOT NULL)
                OR EXISTS (SELECT FROM orchestrator_planner_attempts)
                OR EXISTS (SELECT FROM cost_entries WHERE run_kind='planner') THEN
                RAISE EXCEPTION 'Runtime or planner receipts present. Downgrade refused.';
            END IF;
        END $$
    """)
    op.drop_table(ATTEMPTS)
    op.drop_constraint("ck_orchestrator_step_status", "orchestrator_steps", type_="check")
    op.drop_constraint("ck_orchestrator_run_status", "orchestrator_runs", type_="check")
    op.drop_constraint("uq_orchestrator_request", "orchestrator_runs", type_="unique")
    op.drop_column("orchestrator_runs", "request_key")
