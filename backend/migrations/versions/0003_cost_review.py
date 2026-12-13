"""Preserve submitted charges and the audit trail for administrator review."""

import sqlalchemy as sa
from alembic import op

revision = "0003_cost_review"
down_revision = "0002_m1"


def upgrade() -> None:
    op.add_column("cost_entries", sa.Column("reported_cents", sa.BigInteger()))
    op.add_column("cost_entries", sa.Column("revision", sa.Integer()))
    op.execute("UPDATE cost_entries SET reported_cents = amount_cents, revision = 0")
    op.alter_column("cost_entries", "revision", nullable=False)
    op.add_column("audit_events", sa.Column("request_key", sa.String()))
    op.create_unique_constraint(
        "uq_review_event", "audit_events", ["target_id", "action", "request_key"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_review_event", "audit_events", type_="unique")
    op.drop_column("audit_events", "request_key")
    op.drop_column("cost_entries", "revision")
    op.drop_column("cost_entries", "reported_cents")
