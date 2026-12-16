"""Track each G1-approved local mix and its verified preview separately."""

import sqlalchemy as sa
from alembic import op

revision = "0010_track_a_mix"
down_revision = "0009_track_a"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "track_a_mixes",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("run_id", sa.Uuid(), sa.ForeignKey("track_a_runs.id"), nullable=False),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("request_key", sa.Uuid(), nullable=False),
        sa.Column("input_hash", sa.String(), nullable=False),
        sa.Column("shots", sa.JSON(), nullable=False),
        sa.Column("audio_version_id", sa.Uuid(), sa.ForeignKey("asset_versions.id")),
        sa.Column("audio_rights", sa.String()),
        sa.Column("frame_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("error", sa.String()),
        sa.Column("output_version_id", sa.Uuid(), unique=True),
        sa.Column("actual_frames", sa.JSON(), nullable=False),
        sa.Column("mp4_size", sa.Integer()),
        sa.Column("mp4_sha256", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True)),
        sa.Column("finished_at", sa.DateTime(timezone=True)),
        sa.UniqueConstraint("run_id", "version"),
        sa.UniqueConstraint("run_id", "request_key"),
        sa.CheckConstraint("version > 0 AND frame_count > 0"),
        sa.CheckConstraint("status IN ('queued', 'running', 'waiting_review', 'failed')"),
        sa.CheckConstraint("(status = 'waiting_review') = (output_version_id IS NOT NULL)"),
    )
    for field in ("project_id", "status"):
        op.create_index(f"ix_track_a_mixes_{field}", "track_a_mixes", [field])


def downgrade() -> None:
    op.execute("LOCK TABLE track_a_mixes IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM track_a_mixes) THEN
                RAISE EXCEPTION 'Mix records exist. Preserve them before downgrade.';
            END IF;
        END $$;
    """)
    op.drop_table("track_a_mixes")
