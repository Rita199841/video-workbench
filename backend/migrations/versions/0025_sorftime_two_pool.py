"""Optional observation and provenance for research links."""

import sqlalchemy as sa
from alembic import op

revision = "0025_sorftime_two_pool"
down_revision = "0024_agent_chat_memory"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("research_items", sa.Column("metrics_json", sa.JSON(none_as_null=True)))
    op.add_column("research_items", sa.Column("evidence_id", sa.String()))


def downgrade():
    guard = """EXISTS (SELECT 1 FROM research_items
               WHERE metrics_json IS NOT NULL OR evidence_id IS NOT NULL)"""
    if op.get_context().dialect.name == "postgresql":
        op.execute("LOCK TABLE research_items IN ACCESS EXCLUSIVE MODE")
        op.execute(f"""DO $$ BEGIN IF {guard} THEN RAISE EXCEPTION
                    'Research evidence exists. Downgrade refused.'; END IF; END $$""")
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("Research evidence exists. Downgrade refused.")
    op.drop_column("research_items", "evidence_id")
    op.drop_column("research_items", "metrics_json")
