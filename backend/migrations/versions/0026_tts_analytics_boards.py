"""Local shop observations and optional visual fingerprints."""

import sqlalchemy as sa
from alembic import op

revision = "0026_tts_analytics_boards"
down_revision = "0025_sorftime_two_pool"
branch_labels = None
depends_on = None


def upgrade():
    col = sa.Column
    op.create_table(
        "tts_snapshots",
        col("id", sa.Uuid, primary_key=True),
        col("project_id", sa.Uuid, sa.ForeignKey("projects.id"), nullable=False, index=True),
        col("actor_id", sa.Uuid, sa.ForeignKey("users.id"), nullable=False),
        col("shop_label", sa.String(120), nullable=False),
        col("market", sa.String(16), nullable=False),
        col("currency", sa.String(8), nullable=False),
        col("timezone", sa.String(64), nullable=False),
        col("date_start", sa.Date, nullable=False),
        col("date_end", sa.Date, nullable=False),
        col("raw_sha256", sa.String(64), nullable=False),
        col("total_count", sa.Integer),
        col("loaded_count", sa.Integer, nullable=False),
        col("has_more", sa.Boolean, nullable=False),
        col("detail_status_json", sa.JSON, nullable=False),
        col("summary_json", sa.JSON, nullable=False),
        col("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "raw_sha256", name="uq_tts_snapshot_hash"),
    )
    op.create_table(
        "tts_video_observations",
        col("id", sa.Uuid, primary_key=True),
        col("snapshot_id", sa.Uuid, sa.ForeignKey("tts_snapshots.id"), nullable=False, index=True),
        col("project_id", sa.Uuid, sa.ForeignKey("projects.id"), nullable=False, index=True),
        col("video_id", sa.String(32), nullable=False),
        col("video_title", sa.Text),
        col("publish_time", sa.String),
        col("author_id", sa.String),
        col("author_name", sa.String),
        col("product_ids_json", sa.JSON, nullable=False),
        col("duration", sa.Integer),
        *(
            col(key, sa.BigInteger)
            for key in (
                "views",
                "likes",
                "comments",
                "shares",
                "product_impressions",
                "product_clicks",
                "sku_orders",
                "items_sold",
            )
        ),
        *(
            col(key + "_str", sa.String)
            for key in (
                "gmv",
                "indirect_gmv",
                "attributed_gmv",
                "gpm",
                "ctr",
                "ctor",
                "video_finish_rate",
                "engagement_rate",
            )
        ),
        col("detail_status", sa.String, nullable=False),
        col("evidence_id", sa.String, nullable=False),
        col("rights_status", sa.String, nullable=False, server_default="UNKNOWN"),
        col("media_reuse_status", sa.String, nullable=False, server_default="UNKNOWN"),
        sa.UniqueConstraint("snapshot_id", "video_id", name="uq_tts_snapshot_video"),
    )
    op.add_column("asset_versions", col("dhash", sa.String(16)))
    op.create_index("ix_asset_versions_dhash", "asset_versions", ["dhash"])


def downgrade():
    guard = """EXISTS (SELECT 1 FROM tts_snapshots)
           OR EXISTS (SELECT 1 FROM tts_video_observations)
           OR EXISTS (SELECT 1 FROM asset_versions WHERE dhash IS NOT NULL)"""
    if op.get_context().dialect.name == "postgresql":
        op.execute(
            "LOCK TABLE tts_snapshots, tts_video_observations, asset_versions "
            "IN ACCESS EXCLUSIVE MODE"
        )
        op.execute(f"""DO $$ BEGIN IF {guard} THEN RAISE EXCEPTION
                    'TTS snapshot or dhash exists. Downgrade refused.'; END IF; END $$""")
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("TTS snapshot or dhash exists. Downgrade refused.")
    op.drop_index("ix_asset_versions_dhash", table_name="asset_versions")
    op.drop_column("asset_versions", "dhash")
    op.drop_table("tts_video_observations")
    op.drop_table("tts_snapshots")
