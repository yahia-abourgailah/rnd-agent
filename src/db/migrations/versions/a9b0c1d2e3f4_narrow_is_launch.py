"""Recompute is_launch for Property Finder: launches, not open inventory.

The collector mapped constructionPhase in {pre_launch, launch,
under_construction, off_plan} to is_launch. Three of those values do not exist
in the feed, so the rule reduced to under_construction and flagged every project
being built — 934 of 1,354 — which is open inventory. Nawy's flag comes from its
curated new-launches page and is correct; only Property Finder rows change.

Recomputed from raw rather than waiting for a collection run: the payload is
already stored, and the answer is deterministic.

Revision ID: a9b0c1d2e3f4
Revises: f8a9b0c1d2e3
"""

from alembic import op

revision = "a9b0c1d2e3f4"
down_revision = "f8a9b0c1d2e3"
branch_labels = None
depends_on = None

_PROPERTY_FINDER = "property_finder"


def upgrade() -> None:
    op.execute(
        f"""
        UPDATE projects p
        SET is_launch = (p.raw->>'constructionPhase' = 'not_started')
        FROM sources s
        WHERE s.id = p.source_id
          AND s.name = '{_PROPERTY_FINDER}'
          AND p.raw ? 'constructionPhase'
        """
    )


def downgrade() -> None:
    op.execute(
        f"""
        UPDATE projects p
        SET is_launch = (p.raw->>'constructionPhase' = 'under_construction')
        FROM sources s
        WHERE s.id = p.source_id
          AND s.name = '{_PROPERTY_FINDER}'
          AND p.raw ? 'constructionPhase'
        """
    )
