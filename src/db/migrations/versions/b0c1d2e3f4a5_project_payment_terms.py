"""Give published payment terms their own columns.

The insights API read a down payment by digging two source-specific paths out
of `projects.raw` inside a SQL expression — Nawy nests it under `developerPlan`,
Property Finder puts it at the top level. A portal renaming either key would
have emptied /insights/payment-terms with no error anywhere. The paths now live
with the collector that knows them (collect/field_map.py) and land in typed
columns here.

Backfilled from the stored payloads rather than waiting for a collection run:
the answer is deterministic and the raw records are already held. The backfill
reproduces the expression it replaces exactly, so the endpoint's numbers do not
move. Values that are not numeric text are left NULL rather than failing the
migration.

Revision ID: b0c1d2e3f4a5
Revises: a9b0c1d2e3f4
"""

import sqlalchemy as sa
from alembic import op

revision = "b0c1d2e3f4a5"
down_revision = "a9b0c1d2e3f4"
branch_labels = None
depends_on = None

_NUMERIC_TEXT = r"^-?[0-9]+(\.[0-9]+)?$"

_COLUMNS = ("down_payment_pct", "installment_years", "monthly_installment")

_CONSTRAINTS = (
    (
        "ck_projects_down_payment_pct_is_percentage",
        "down_payment_pct IS NULL OR down_payment_pct BETWEEN 0 AND 100",
    ),
    (
        "ck_projects_installment_years_non_negative",
        "installment_years IS NULL OR installment_years >= 0",
    ),
    (
        "ck_projects_monthly_installment_non_negative",
        "monthly_installment IS NULL OR monthly_installment >= 0",
    ),
)


def upgrade() -> None:
    for column in _COLUMNS:
        op.add_column("projects", sa.Column(column, sa.Float(), nullable=True))

    op.execute(
        f"""
        WITH readable AS (
            SELECT id,
                   CASE WHEN published ~ '{_NUMERIC_TEXT}' THEN published::float END AS value
            FROM (
                SELECT id,
                       COALESCE(
                           raw->'developerPlan'->>'downPaymentPercentage',
                           raw->>'downPaymentPercentage'
                       ) AS published
                FROM projects
            ) AS stated
        )
        UPDATE projects p
        SET down_payment_pct = readable.value
        FROM readable
        WHERE readable.id = p.id
          AND readable.value BETWEEN 0 AND 100
        """
    )
    op.execute(
        f"""
        WITH readable AS (
            SELECT id,
                   CASE WHEN published ~ '{_NUMERIC_TEXT}' THEN published::float END AS value
            FROM (
                SELECT id, raw->'developerPlan'->>'numberOfInstallmentYears' AS published
                FROM projects
            ) AS stated
        )
        UPDATE projects p
        SET installment_years = readable.value
        FROM readable
        WHERE readable.id = p.id
          AND readable.value >= 0
        """
    )

    for name, condition in _CONSTRAINTS:
        op.create_check_constraint(name, "projects", condition)


def downgrade() -> None:
    for name, _ in _CONSTRAINTS:
        op.drop_constraint(name, "projects", type_="check")
    for column in _COLUMNS:
        op.drop_column("projects", column)
