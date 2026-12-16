"""Use one review ledger for both tracks, bound to each exact output pair."""

import sqlalchemy as sa
from alembic import op

revision = "0011_track_a_review"
down_revision = "0010_track_a_mix"
branch_labels = None
depends_on = None

MIX = "track_a_mixes"
REVIEWS = "render_reviews"


def upgrade() -> None:
    op.add_column(MIX, sa.Column("parent_mix_id", sa.Uuid()))
    op.create_foreign_key("fk_mix_parent", MIX, MIX, ["parent_mix_id"], ["id"])
    op.create_index("ix_track_a_mixes_parent_mix_id", MIX, ["parent_mix_id"])
    op.add_column(MIX, sa.Column("review_decision", sa.String()))
    op.add_column(
        MIX, sa.Column("selected", sa.Boolean(), nullable=False, server_default=sa.false())
    )
    op.create_check_constraint(
        "ck_mix_decision",
        MIX,
        "review_decision IS NULL OR (output_version_id IS NOT NULL AND "
        "review_decision IN ('approved','changes_requested'))",
    )
    op.create_check_constraint(
        "ck_mix_selected",
        MIX,
        "NOT selected OR (review_decision IS NOT NULL AND review_decision = 'approved')",
    )
    op.create_index(
        "uq_mix_selected", MIX, ["run_id"], unique=True, postgresql_where=sa.text("selected")
    )

    op.add_column(REVIEWS, sa.Column("mix_id", sa.Uuid()))
    op.add_column(REVIEWS, sa.Column("end_ms", sa.Integer()))
    op.add_column(REVIEWS, sa.Column("review_context", sa.JSON()))
    op.create_unique_constraint("uq_mix_review_request", REVIEWS, ["mix_id", "request_key"])
    # Install both composite foreign keys before removing the original B-only output FK.
    for table, track, column in (("render_runs", "render", "render_id"), (MIX, "mix", "mix_id")):
        op.create_unique_constraint(f"uq_{track}_output_pair", table, ["id", "output_version_id"])
        op.create_foreign_key(
            f"fk_review_{track}_output",
            REVIEWS,
            table,
            [column, "output_version_id"],
            ["id", "output_version_id"],
        )
    op.create_check_constraint(
        "ck_review_one_source", REVIEWS, "(render_id IS NULL) <> (mix_id IS NULL)"
    )
    op.alter_column(REVIEWS, "render_id", nullable=True)
    op.drop_constraint("render_reviews_output_version_id_fkey", REVIEWS, type_="foreignkey")


def downgrade() -> None:
    op.execute("LOCK TABLE track_a_mixes, render_reviews IN ACCESS EXCLUSIVE MODE")
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM render_reviews WHERE mix_id IS NOT NULL)
               OR EXISTS (SELECT 1 FROM track_a_mixes WHERE parent_mix_id IS NOT NULL
                          OR review_decision IS NOT NULL OR selected) THEN
                RAISE EXCEPTION 'Preserve Track A decisions, selections and revisions first.';
            END IF;
        END $$;
    """)
    op.alter_column(REVIEWS, "render_id", nullable=False)
    op.create_foreign_key(
        "render_reviews_output_version_id_fkey",
        REVIEWS,
        "render_runs",
        ["output_version_id"],
        ["output_version_id"],
    )
    for table, track in (("render_runs", "render"), (MIX, "mix")):
        op.drop_constraint(f"fk_review_{track}_output", REVIEWS, type_="foreignkey")
        op.drop_constraint(f"uq_{track}_output_pair", table, type_="unique")
    op.drop_constraint("ck_review_one_source", REVIEWS, type_="check")
    op.drop_constraint("uq_mix_review_request", REVIEWS, type_="unique")
    for column in ("review_context", "end_ms", "mix_id"):
        op.drop_column(REVIEWS, column)
    op.drop_index("uq_mix_selected", table_name=MIX)
    op.drop_index("ix_track_a_mixes_parent_mix_id", table_name=MIX)
    op.drop_constraint("ck_mix_selected", MIX, type_="check")
    op.drop_constraint("ck_mix_decision", MIX, type_="check")
    op.drop_constraint("fk_mix_parent", MIX, type_="foreignkey")
    for column in ("selected", "review_decision", "parent_mix_id"):
        op.drop_column(MIX, column)
