"""Let a project or unit be retired when its source stops listing it.

The catalogue only ever upserted, so a project a portal withdrew stayed in it
for good and every insights endpoint kept counting it. A delisting was already
recorded as an availability snapshot with is_listed=false, but nothing on the
row itself, so nothing that reads projects or units could see it.

Nothing here hard-deletes. `launch_intel_app` has no DELETE on the catalogue
(scripts/setup_roles.sql), which is the grant that makes a hard delete
impossible rather than merely discouraged; retiring is an UPDATE of deleted_at.

The indexes are partial on the live rows, which is what every read filters to.

Revision ID: c1d2e3f4a5b6
Revises: b0c1d2e3f4a5
"""

import sqlalchemy as sa
from alembic import op

revision = "c1d2e3f4a5b6"
down_revision = "b0c1d2e3f4a5"
branch_labels = None
depends_on = None

_TABLES = ("projects", "units")


def upgrade() -> None:
    for table in _TABLES:
        op.add_column(
            table, sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=True)
        )
        op.create_index(
            f"ix_{table}_live",
            table,
            ["source_id"],
            postgresql_where=sa.text("deleted_at IS NULL"),
        )


def downgrade() -> None:
    for table in _TABLES:
        op.drop_index(f"ix_{table}_live", table_name=table)
        op.drop_column(table, "deleted_at")
