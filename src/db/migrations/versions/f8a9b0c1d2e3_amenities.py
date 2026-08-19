"""Promote amenities out of the raw payload into their own tables.

Property Finder publishes a fixed vocabulary of facilities with stable ids —
79 of them, mapping one-to-one onto their names — and we have been storing the
whole array inside projects.raw where nothing can query it. 1,285 of its 1,354
projects carry them.

Backfilled from raw in this migration rather than waiting for a collection run,
because the data is already here and collection is measured in hours.

Revision ID: f8a9b0c1d2e3
Revises: e7f8a9b0c1d2
"""

import sqlalchemy as sa
from alembic import op

revision = "f8a9b0c1d2e3"
down_revision = "e7f8a9b0c1d2"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "amenities",
        sa.Column("id", sa.dialects.postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("source_id", sa.Integer(), sa.ForeignKey("sources.id"), nullable=False),
        sa.Column("external_ref", sa.String(length=128), nullable=False),
        sa.Column("name", sa.String(length=128), nullable=False),
        sa.UniqueConstraint("external_ref", name="uq_amenities_ref"),
    )
    op.create_index("ix_amenities_name", "amenities", ["name"])

    op.create_table(
        "project_amenities",
        sa.Column(
            "project_id",
            sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("projects.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column(
            "amenity_id",
            sa.dialects.postgresql.UUID(as_uuid=True),
            sa.ForeignKey("amenities.id", ondelete="CASCADE"),
            primary_key=True,
        ),
    )
    op.create_index("ix_project_amenities_amenity", "project_amenities", ["amenity_id"])

    # Backfill. Keyed on the source's own amenity id so a later collection run
    # upserts onto these rows instead of duplicating them.
    op.execute(
        """
        INSERT INTO amenities (id, source_id, external_ref, name)
        SELECT gen_random_uuid(),
               p.source_id,
               s.name || ':' || (a->>'id'),
               a->>'name'
        FROM projects p
        JOIN sources s ON s.id = p.source_id
        CROSS JOIN LATERAL jsonb_array_elements(p.raw->'amenities') a
        WHERE jsonb_typeof(p.raw->'amenities') = 'array'
          AND a->>'id' IS NOT NULL
          AND a->>'name' IS NOT NULL
        GROUP BY p.source_id, s.name, a->>'id', a->>'name'
        ON CONFLICT (external_ref) DO NOTHING
        """
    )
    op.execute(
        """
        INSERT INTO project_amenities (project_id, amenity_id)
        SELECT DISTINCT p.id, am.id
        FROM projects p
        JOIN sources s ON s.id = p.source_id
        CROSS JOIN LATERAL jsonb_array_elements(p.raw->'amenities') a
        JOIN amenities am ON am.external_ref = s.name || ':' || (a->>'id')
        WHERE jsonb_typeof(p.raw->'amenities') = 'array'
        ON CONFLICT DO NOTHING
        """
    )


def downgrade() -> None:
    op.drop_index("ix_project_amenities_amenity", table_name="project_amenities")
    op.drop_table("project_amenities")
    op.drop_index("ix_amenities_name", table_name="amenities")
    op.drop_table("amenities")
