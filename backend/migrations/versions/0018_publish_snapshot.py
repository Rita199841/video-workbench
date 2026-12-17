"""Pin the private video location from the signed G3 identity, never from today's selection."""

import sqlalchemy as sa
from alembic import op

revision = "0018_publish_snapshot"
down_revision = "0017_paid_settlement"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("publish_plans", sa.Column("video_storage_key", sa.String()))
    # 0015 already signed the project, output version, line, length and checksum.
    # Leave the signed JSON, G3 digest, approval and existing handoff rows untouched.
    op.execute("""
        UPDATE publish_plans SET video_storage_key =
            'projects/' || project_id::text ||
            CASE snapshot->>'line'
                WHEN 'A' THEN '/track-a/' || output_version_id::text || '/preview.mp4'
                WHEN 'B' THEN '/deliveries/' || output_version_id::text || '/final.mp4'
            END
    """)
    op.alter_column("publish_plans", "video_storage_key", nullable=False)


def downgrade():
    op.drop_column("publish_plans", "video_storage_key")
