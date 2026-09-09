"""Retiring a row only means something if the reads exclude it.

Absence was already recorded as an availability snapshot with is_listed=false,
but nothing on the project row, so every insights endpoint kept counting
withdrawn projects. These assert the filter is applied where it has to be.
"""

from sqlalchemy import func, select

from api.queries import live_projects, live_units, scoped
from db.tables import Project, Unit


def _sql(stmt) -> str:
    return str(stmt.compile(compile_kwargs={"literal_binds": True}))


def test_every_scoped_read_excludes_retired_projects():
    """`scoped` is the one chokepoint every project read goes through."""
    compiled = _sql(scoped(select(func.count(Project.id)), source=None, zone=None))

    assert "projects.deleted_at IS NULL" in compiled


def test_the_filter_is_not_optional_on_dedup():
    """Counting the whole market, duplicates included, still excludes the dead."""
    compiled = _sql(
        scoped(select(func.count(Project.id)), source=None, zone=None, dedup=False)
    )

    assert "projects.deleted_at IS NULL" in compiled


def test_the_live_filters_name_the_right_columns():
    assert _sql(select(Project.id).where(live_projects())).endswith(
        "projects.deleted_at IS NULL"
    )
    assert _sql(select(Unit.id).where(live_units())).endswith("units.deleted_at IS NULL")
