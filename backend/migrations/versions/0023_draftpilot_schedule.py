"""Add draft handoffs without reinterpreting offline exports."""

import sqlalchemy as sa
from alembic import op

revision = "0023_draftpilot_schedule"
down_revision = "0022_daily_automation"
branch_labels = None
depends_on = None

OLD = "'exported','simulated','failed','needs_review','confirmed_sent','retry_allowed'"
NEW = OLD + ",'push_queued','pushing','draft_saved'"


def upgrade():
    with op.batch_alter_table("publish_attempts") as batch:
        batch.drop_constraint("ck_publish_attempt", type_="check")
        batch.create_check_constraint("ck_publish_attempt", f"status IN ({NEW})")
        batch.add_column(
            sa.Column("delivery_channel", sa.String(), nullable=False, server_default="offline_zip")
        )
        batch.create_check_constraint(
            "ck_publish_channel", "delivery_channel IN ('offline_zip','draftpilot')"
        )
        for name in ("device_key", "published_url", "platform_video_id"):
            batch.add_column(sa.Column(name, sa.String()))
        batch.add_column(sa.Column("published_at", sa.DateTime(timezone=True)))
    op.create_table(
        "draftpilot_jobs",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column(
            "attempt_id",
            sa.Uuid(),
            sa.ForeignKey("publish_attempts.id"),
            unique=True,
            nullable=False,
        ),
        sa.Column("device_key", sa.String(), nullable=False),
        sa.Column("job_id", sa.String(), unique=True, nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("expected_duration", sa.Float()),
        sa.Column("actual_duration", sa.Float()),
        sa.Column("screenshot_storage_key", sa.String()),
        sa.Column("error", sa.String(), nullable=False, server_default=""),
        sa.Column("lease_expires_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.CheckConstraint(
            "status IN ('queued','running','success','failed','needs_review')",
            name="ck_draftpilot_job",
        ),
    )
    only_running = sa.text("status = 'running'")
    op.create_index(
        "uq_draftpilot_running",
        "draftpilot_jobs",
        ["device_key"],
        unique=True,
        postgresql_where=only_running,
        sqlite_where=only_running,
    )
    op.create_index(
        "ix_draftpilot_queue", "draftpilot_jobs", ["device_key", "status", "created_at"]
    )


def downgrade():
    guard = f"""EXISTS (SELECT 1 FROM draftpilot_jobs) OR EXISTS (
        SELECT 1 FROM publish_attempts WHERE status NOT IN ({OLD})
        OR delivery_channel <> 'offline_zip' OR device_key IS NOT NULL
        OR published_url IS NOT NULL OR platform_video_id IS NOT NULL OR published_at IS NOT NULL
    )"""
    if op.get_context().dialect.name == "postgresql":
        op.execute("LOCK TABLE publish_attempts, draftpilot_jobs IN ACCESS EXCLUSIVE MODE")
        op.execute(f"""DO $$ BEGIN IF {guard} THEN
            RAISE EXCEPTION 'DraftPilot or publication data exists. Downgrade refused.';
            END IF; END $$""")
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("DraftPilot or publication data exists. Downgrade refused.")
    op.drop_table("draftpilot_jobs")
    with op.batch_alter_table("publish_attempts") as batch:
        batch.drop_constraint("ck_publish_channel", type_="check")
        batch.drop_constraint("ck_publish_attempt", type_="check")
        batch.create_check_constraint("ck_publish_attempt", f"status IN ({OLD})")
        for name in (
            "device_key",
            "delivery_channel",
            "published_url",
            "platform_video_id",
            "published_at",
        ):
            batch.drop_column(name)
