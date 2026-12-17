"""Keep generation receipts and immutable source evidence on the shared title records."""

import sqlalchemy as sa
from alembic import op

revision = "0013_title_generation"
down_revision = "0012_titles"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Leave previous imports and their fingerprints intact. Older CSVs may lack a family.
    op.add_column("title_resources", sa.Column("family", sa.String()))
    op.add_column("title_batches", sa.Column("generation", sa.JSON()))
    op.add_column("title_candidates", sa.Column("generation", sa.JSON()))


def downgrade() -> None:
    op.execute(
        "LOCK TABLE title_batches, title_resources, title_candidates IN ACCESS EXCLUSIVE MODE"
    )
    op.execute("""
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM title_batches WHERE generation IS NOT NULL)
               OR EXISTS (SELECT 1 FROM title_candidates WHERE generation IS NOT NULL)
               OR EXISTS (SELECT 1 FROM title_resources WHERE family IS NOT NULL) THEN
                RAISE EXCEPTION 'Preserve generated titles and family decisions first.';
            END IF;
        END $$;
    """)
    op.drop_column("title_candidates", "generation")
    op.drop_column("title_batches", "generation")
    op.drop_column("title_resources", "family")
