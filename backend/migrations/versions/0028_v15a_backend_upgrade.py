"""Project media taxonomy, frozen mix settings and controlled reference downloads."""

import sqlalchemy as sa
from alembic import op

revision = "0028_v15a_backend_upgrade"
down_revision = "0027_daily_track_a_mix"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("tts_video_observations", sa.Column("category", sa.String(128)))
    for table in ("assets", "uploads"):
        op.add_column(
            table, sa.Column("product_code", sa.String(64), nullable=False, server_default="common")
        )
        op.add_column(table, sa.Column("category_code", sa.String(64)))
    op.add_column("track_a_runs", sa.Column("mix_policy", sa.JSON(none_as_null=True)))
    for key, size in (("voice_source", 32), ("synthesis_mode", 32), ("product_code", 64)):
        op.add_column("track_a_mixes", sa.Column(key, sa.String(size)))
    op.create_table(
        "research_downloads",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("project_id", sa.Uuid(), sa.ForeignKey("projects.id"), nullable=False),
        sa.Column("actor_id", sa.Uuid(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("request_id", sa.Uuid(), nullable=False),
        sa.Column("requested_item_id", sa.Uuid(), sa.ForeignKey("research_items.id")),
        sa.Column("source_url", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("asset_id", sa.Uuid(), sa.ForeignKey("assets.id")),
        sa.Column("research_item_id", sa.Uuid(), sa.ForeignKey("research_items.id")),
        sa.Column("metadata_json", sa.JSON(), nullable=False),
        sa.Column("error", sa.String()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint("project_id", "request_id", name="uq_download_request"),
        sa.CheckConstraint(
            "status in ('queued','running','succeeded','failed')", name="ck_download_status"
        ),
    )
    op.create_index("ix_research_downloads_project_id", "research_downloads", ["project_id"])


def downgrade():
    guard = """EXISTS (SELECT 1 FROM research_downloads)
    OR EXISTS (SELECT 1 FROM tts_video_observations WHERE category IS NOT NULL)
    OR EXISTS (SELECT 1 FROM assets WHERE product_code <> 'common' OR category_code IS NOT NULL)
    OR EXISTS (SELECT 1 FROM uploads WHERE product_code <> 'common' OR category_code IS NOT NULL)
    OR EXISTS (SELECT 1 FROM track_a_runs WHERE mix_policy IS NOT NULL)
    OR EXISTS (SELECT 1 FROM track_a_mixes WHERE
       voice_source IS NOT NULL OR product_code IS NOT NULL OR synthesis_mode IS NOT NULL)"""
    if op.get_context().dialect.name == "postgresql":
        op.execute(
            "LOCK TABLE tts_video_observations, assets, "
            "uploads, track_a_runs, track_a_mixes, "
            "research_downloads IN ACCESS EXCLUSIVE MODE"
        )
        op.execute(
            f"DO $$ BEGIN IF {guard} THEN RAISE EXCEPTION "
            "'V1.5-A data exists. Downgrade refused.'; END IF; END $$"
        )
    elif op.get_bind().scalar(sa.text(f"SELECT {guard}")):
        raise RuntimeError("V1.5-A data exists. Downgrade refused.")
    op.drop_column("tts_video_observations", "category")
    op.drop_table("research_downloads")
    for key in ("synthesis_mode", "voice_source", "product_code"):
        op.drop_column("track_a_mixes", key)
    op.drop_column("track_a_runs", "mix_policy")
    for table in ("uploads", "assets"):
        op.drop_column(table, "category_code")
        op.drop_column(table, "product_code")
