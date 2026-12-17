"""Distinguish estimates from confirmed charges and scope unresolved receipts by executor."""

import sqlalchemy as sa
from alembic import op

revision = "0017_paid_settlement"
down_revision = "0016_phase1_foundation"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("cost_entries", sa.Column("run_kind", sa.String()))
    op.add_column(
        "cost_entries",
        sa.Column("estimated", sa.Boolean(), nullable=False, server_default=sa.false()),
    )
    # Use actual task links. User-supplied manual receipt IDs can contain colons.
    for kind, table in (
        ("analysis", "video_analysis_runs"),
        ("storyboard", "storyboard_runs"),
        ("title_rewrite", "title_rewrites"),
    ):
        op.execute(
            f"UPDATE cost_entries c SET run_kind = '{kind}' FROM {table} r "
            "WHERE c.id = r.charge_id AND c.project_id = r.project_id"
        )
    op.create_check_constraint(
        "ck_cost_estimate",
        "cost_entries",
        "NOT estimated OR (amount_cents IS NOT NULL AND run_kind IS NOT NULL)",
    )


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM cost_entries WHERE estimated) THEN
                RAISE EXCEPTION 'Reconcile estimated charges before downgrading.';
            END IF;
        END $$
    """)
    op.drop_constraint("ck_cost_estimate", "cost_entries", type_="check")
    op.drop_column("cost_entries", "estimated")
    op.drop_column("cost_entries", "run_kind")
