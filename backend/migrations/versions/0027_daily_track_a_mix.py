"""Attribute automatic versions and forbid duplicate daily cuts within a project."""

import sqlalchemy as sa
from alembic import op

revision = "0027_daily_track_a_mix"
down_revision = "0026_tts_analytics_boards"
branch_labels = None
depends_on = None

TABLE = "track_a_mixes"


def upgrade():
    with op.batch_alter_table(TABLE) as batch:
        batch.add_column(sa.Column("daily_batch_id", sa.Uuid(), nullable=True))
        batch.add_column(sa.Column("combo_fingerprint", sa.String(64), nullable=True))
        batch.create_foreign_key(
            "fk_mix_daily_batch", "daily_automation_batches", ["daily_batch_id"], ["id"]
        )
        batch.create_index("ix_track_a_mixes_daily_batch_id", ["daily_batch_id"])
        batch.create_index("uq_mix_project_combo", ["project_id", "combo_fingerprint"], unique=True)


def downgrade():
    guard = """EXISTS (SELECT 1 FROM track_a_mixes
               WHERE daily_batch_id IS NOT NULL OR combo_fingerprint IS NOT NULL)"""
    if op.get_context().dialect.name == "postgresql":
        op.execute("LOCK TABLE track_a_mixes IN ACCESS EXCLUSIVE MODE")
        op.execute(f"""DO $$ BEGIN IF {guard} THEN RAISE EXCEPTION
                   'Daily mix data exists. Downgrade refused.'; END IF; END $$""")
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("Daily mix data exists. Downgrade refused.")
    with op.batch_alter_table(TABLE) as batch:
        batch.drop_index("uq_mix_project_combo")
        batch.drop_index("ix_track_a_mixes_daily_batch_id")
        batch.drop_constraint("fk_mix_daily_batch", type_="foreignkey")
        batch.drop_column("combo_fingerprint")
        batch.drop_column("daily_batch_id")
