"""Drop launches, fetch_log and raw_content — the crawl path that fed them is gone

These three tables served the watch -> extract pipeline: fetch a page, store its
text once by hash, log the fetch, and write whatever the LLM extracted into
`launches`. Nothing ever read `launches` back. No API route, no metric, no
export and no chatbot tool queried it; the launch feed at /launches has always
been built from the relational catalogue, and `projects.is_launch` is now the
launch signal. It was a write-only table with an LLM bill attached.

Keeping them was not free. The chatbot introspects the whole public schema, so
a table that silently stopped updating is one the model can still answer from.

Dropped in dependency order — `launches` and `fetch_log` both reference
`raw_content.content_hash`.

The downgrade rebuilds the schema, not the rows. Nothing writes these tables any
more, so it recreates them empty; the data is not recoverable from here.

Revision ID: d2e3f4a5b6c7
Revises: c1d2e3f4a5b6
Create Date: 2026-09-10
"""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "d2e3f4a5b6c7"
down_revision = "c1d2e3f4a5b6"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_index("ix_launches_project_developer", table_name="launches")
    op.drop_table("launches")
    op.drop_index("ix_fetch_log_url_fetched_at", table_name="fetch_log")
    op.drop_table("fetch_log")
    op.drop_table("raw_content")


def downgrade() -> None:
    op.create_table(
        "raw_content",
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("content", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=16), nullable=False),
        sa.Column("byte_size", sa.BigInteger(), nullable=False),
        sa.Column("first_stored_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("content_hash"),
    )
    op.create_table(
        "fetch_log",
        sa.Column("id", sa.BigInteger(), autoincrement=True, nullable=False),
        sa.Column("source_name", sa.String(length=100), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("fetched_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("changed", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(["content_hash"], ["raw_content.content_hash"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_fetch_log_url_fetched_at", "fetch_log", ["url", "fetched_at"], unique=False
    )
    op.create_table(
        "launches",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("project_id", sa.UUID(), nullable=True),
        sa.Column("developer", sa.String(length=255), nullable=True),
        sa.Column("project_name", sa.String(length=255), nullable=False),
        sa.Column("launch_type", sa.String(length=32), nullable=False),
        sa.Column("location_raw", sa.Text(), nullable=True),
        sa.Column("zone", sa.String(length=255), nullable=True),
        sa.Column("property_types", postgresql.ARRAY(sa.String()), nullable=False),
        sa.Column("unit_sizes", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("price_from", sa.Float(), nullable=True),
        sa.Column("price_per_sqm", sa.Float(), nullable=True),
        sa.Column("payment_plan", sa.Text(), nullable=True),
        sa.Column("delivery_date", sa.String(length=64), nullable=True),
        sa.Column("availability", sa.String(length=255), nullable=True),
        sa.Column("source_url", sa.Text(), nullable=False),
        sa.Column("source_type", sa.String(length=32), nullable=False),
        sa.Column("first_seen_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confidence", sa.Float(), nullable=False),
        sa.Column("raw_content_hash", sa.String(length=64), nullable=False),
        sa.ForeignKeyConstraint(["project_id"], ["projects.id"]),
        sa.ForeignKeyConstraint(["raw_content_hash"], ["raw_content.content_hash"]),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_launches_project_developer",
        "launches",
        ["project_name", "developer"],
        unique=False,
    )
