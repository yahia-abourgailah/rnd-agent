"""Record whether a source still lists a project at each snapshot.

Until now a project that vanished from a source simply stopped receiving
snapshot rows, which is indistinguishable from a run that never reached it. The
distinction is the raw material for absorption analysis — a delisting is the
only signal in the dataset that a project sold out or was withdrawn.

Existing rows backfill to true: every snapshot already written was, by
construction, written because the source was listing that project.

Revision ID: e7f8a9b0c1d2
Revises: d6e7f8a9b0c1
"""

import sqlalchemy as sa
from alembic import op

revision = "e7f8a9b0c1d2"
down_revision = "d6e7f8a9b0c1"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "availability",
        sa.Column("is_listed", sa.Boolean(), nullable=False, server_default=sa.true()),
    )
    # The default exists to backfill; leaving it in place would let an INSERT
    # that forgets the column look deliberate.
    op.alter_column("availability", "is_listed", server_default=None)
    op.create_index(
        "ix_availability_project_snapshot", "availability", ["project_id", "snapshot_at"]
    )


def downgrade() -> None:
    op.drop_index("ix_availability_project_snapshot", table_name="availability")
    op.drop_column("availability", "is_listed")
