"""2 GiB is one byte past INT_MAX. Preserve originals and optional proxy metadata."""

import sqlalchemy as sa
from alembic import op

revision = "0019_large_media"
down_revision = "0018_publish_snapshot"
branch_labels = None
depends_on = None

SIZES = (("uploads", "size_bytes"), ("asset_versions", "size_bytes"), ("track_a_mixes", "mp4_size"))


def upgrade():
    for table, column in SIZES:
        op.alter_column(table, column, type_=sa.BigInteger(), existing_type=sa.Integer())
    op.add_column("asset_versions", sa.Column("proxy_720", sa.JSON()))


def downgrade():
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (SELECT FROM asset_versions WHERE proxy_720 IS NOT NULL)
                OR EXISTS (SELECT FROM uploads WHERE size_bytes > 2147483647)
                OR EXISTS (SELECT FROM asset_versions WHERE size_bytes > 2147483647)
                OR EXISTS (SELECT FROM track_a_mixes WHERE mp4_size > 2147483647) THEN
                RAISE EXCEPTION 'Large media or proxy metadata present. Downgrade refused.';
            END IF;
        END $$
    """)
    op.drop_column("asset_versions", "proxy_720")
    for table, column in SIZES:
        op.alter_column(table, column, type_=sa.Integer(), existing_type=sa.BigInteger())
