"""Project title imports, resources and version-bound candidates.

Revision: 0012_titles
Revises: 0011_track_a_review
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0012_titles"
down_revision: str | Sequence[str] | None = "0011_track_a_review"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "title_batches",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("fingerprint", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("project_id", "fingerprint"),
    )
    op.create_table(
        "title_resources",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=False),
        sa.Column("kind", sa.String(), nullable=False),
        sa.Column("external_id", sa.String(), nullable=False),
        sa.Column("product_id", sa.String(), nullable=False),
        sa.Column("normalized", sa.String(), nullable=False),
        sa.Column("search_text", sa.String(), nullable=False),
        sa.Column("fields", sa.JSON(), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["title_batches.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("batch_id", "external_id"),
    )
    op.create_index(
        "ix_title_library", "title_resources", ["project_id", "kind", "product_id"], unique=False
    )
    op.create_table(
        "title_candidates",
        sa.Column("project_id", sa.Uuid(), nullable=False),
        sa.Column("actor_id", sa.Uuid(), nullable=False),
        sa.Column("mix_id", sa.Uuid(), nullable=True),
        sa.Column("render_id", sa.Uuid(), nullable=True),
        sa.Column("output_version_id", sa.Uuid(), nullable=False),
        sa.Column("batch_id", sa.Uuid(), nullable=True),
        sa.Column("edit_id", sa.String(), nullable=False),
        sa.Column("title_id", sa.String(), nullable=False),
        sa.Column("reference_id", sa.Uuid(), nullable=True),
        sa.Column("previous_id", sa.Uuid(), nullable=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("source", sa.String(), nullable=False),
        sa.Column("title", sa.String(), nullable=False),
        sa.Column("normalized", sa.String(), nullable=False),
        sa.Column("hook_family", sa.String(), nullable=False),
        sa.Column("hashtags", sa.JSON(), nullable=False),
        sa.Column("note", sa.String(), nullable=False),
        sa.Column("evidence", sa.String(), nullable=False),
        sa.Column("reason", sa.String(), nullable=False),
        sa.Column("status", sa.String(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.CheckConstraint(
            "version > 0 AND status IN ('active','selected','archived','superseded')",
            name="ck_title_state",
        ),
        sa.CheckConstraint("(mix_id IS NULL) <> (render_id IS NULL)", name="ck_title_source"),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["users.id"],
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["title_batches.id"],
        ),
        sa.ForeignKeyConstraint(
            ["mix_id", "output_version_id"],
            ["track_a_mixes.id", "track_a_mixes.output_version_id"],
            name="fk_title_mix",
        ),
        sa.ForeignKeyConstraint(
            ["previous_id"],
            ["title_candidates.id"],
        ),
        sa.ForeignKeyConstraint(
            ["project_id"],
            ["projects.id"],
        ),
        sa.ForeignKeyConstraint(
            ["reference_id"],
            ["title_resources.id"],
        ),
        sa.ForeignKeyConstraint(
            ["render_id", "output_version_id"],
            ["render_runs.id", "render_runs.output_version_id"],
            name="fk_title_render",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("previous_id"),
    )
    op.create_index(
        op.f("ix_title_candidates_output_version_id"),
        "title_candidates",
        ["output_version_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_title_candidates_project_id"), "title_candidates", ["project_id"], unique=False
    )
    op.create_index(
        "uq_title_selected",
        "title_candidates",
        ["output_version_id"],
        unique=True,
        postgresql_where=sa.text("status = 'selected'"),
        sqlite_where=sa.text("status = 'selected'"),
    )


def downgrade() -> None:
    op.execute(
        "LOCK TABLE title_batches, title_resources, title_candidates IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM title_batches) OR EXISTS (SELECT 1 FROM title_candidates) THEN
                RAISE EXCEPTION 'Preserve project titles and candidate decisions first.';
            END IF;
        END $$;
    """)
    op.drop_index(
        "uq_title_selected",
        table_name="title_candidates",
        postgresql_where=sa.text("status = 'selected'"),
        sqlite_where=sa.text("status = 'selected'"),
    )
    op.drop_index(op.f("ix_title_candidates_project_id"), table_name="title_candidates")
    op.drop_index(op.f("ix_title_candidates_output_version_id"), table_name="title_candidates")
    op.drop_table("title_candidates")
    op.drop_index("ix_title_library", table_name="title_resources")
    op.drop_table("title_resources")
    op.drop_table("title_batches")
