"""Every insights endpoint filters by zone.

Six of the seven previously took the parameter and ignored it — FastAPI dropped
what it did not declare, so a zone-filtered dashboard showed national figures.
0.2 turned that into a 400; this makes the parameter real.

Asserted on compiled SQL because the models use PostgreSQL types SQLite cannot
host, and the suite runs with no database. What matters is that the filter
reaches the query and that the area join happens exactly once.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from api.dependencies import get_session
from api.main import app
from api.queries import join_areas, scoped
from api.security import require_api_key
from db.tables import Project


def _sql(stmt) -> str:
    return str(stmt.compile(compile_kwargs={"literal_binds": True})).lower()


def _insights_paths() -> list[str]:
    def walk(router):
        found = []
        for route in getattr(router, "routes", []):
            if isinstance(route, APIRoute):
                found.append(route)
            elif hasattr(route, "original_router"):
                found.extend(walk(route.original_router))
        return found

    return sorted(r.path for r in walk(app) if r.path.startswith("/insights/"))


#: Answers 404 unless the requested zone exists, so it cannot be exercised
#: against a stub that returns no zones. Covered in test_comparable_zones.py.
#: /glossary describes the API rather than the data, so it takes no zone.
NEEDS_REAL_DATA = {"/insights/comparable-zones", "/insights/glossary"}


def _scopable_paths() -> list[str]:
    return [p for p in _insights_paths() if p not in NEEDS_REAL_DATA]


def _params(path: str) -> set[str]:
    def walk(router):
        found = []
        for route in getattr(router, "routes", []):
            if isinstance(route, APIRoute):
                found.append(route)
            elif hasattr(route, "original_router"):
                found.extend(walk(route.original_router))
        return found

    route = next(r for r in walk(app) if r.path == path)
    return {p.alias for p in route.dependant.query_params}


@pytest.mark.parametrize("path", _scopable_paths())
def test_every_insights_endpoint_accepts_a_zone(path):
    assert "zone" in _params(path), f"{path} still ignores zone"


def test_an_endpoint_that_already_joined_areas_does_not_join_twice():
    """The bug this guards is a 500, not a wrong number: /zones and /whitespace
    build their own area join, so scoped() must be told not to add another or
    Postgres raises 'table name areas specified more than once'."""
    already_joined = join_areas(select(func.count(Project.id)).select_from(Project))

    sql = _sql(scoped(already_joined, None, "New Cairo", areas_joined=True))

    # Two `areas` appear by design — the table and its canonical alias. The
    # unaliased join is the one that must not be duplicated.
    assert sql.count("join areas on") == 1
    assert sql.count("as canonical_area") == 1
    assert "new cairo" in sql


def test_an_endpoint_without_its_own_join_gets_one():
    sql = _sql(scoped(select(func.count(Project.id)), None, "New Cairo"))

    assert sql.count("join areas on") == 1


class CountingSession:
    """Records the SQL each endpoint issues, so the zone filter can be seen
    reaching the query without a database behind it."""

    def __init__(self):
        self.statements = []

    def _record(self, stmt):
        self.statements.append(str(stmt).lower())

    def scalar(self, stmt):
        self._record(stmt)
        if "max(availability.snapshot_at)" in str(stmt):
            return None
        return 10

    def execute(self, stmt):
        self._record(stmt)
        return _Empty()

    def scalars(self, stmt):
        self._record(stmt)
        return _Empty()


class _Empty:
    def all(self):
        return []

    def one(self):
        return (None, None)


@pytest.mark.parametrize("path", _scopable_paths())
def test_a_zone_filter_reaches_the_query(path):
    """Not just accepted — actually applied. A parameter that validates and then
    goes nowhere is the failure this whole task exists to fix."""
    session = CountingSession()
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: session
    try:
        response = TestClient(app).get(path, params={"zone": "New Cairo"})
    finally:
        app.dependency_overrides.clear()

    assert response.status_code == 200, response.text
    assert any("areas" in sql for sql in session.statements), f"{path} ignored zone"


@pytest.mark.parametrize("path", _scopable_paths())
def test_the_envelope_reports_the_zone_it_was_scoped_to(path):
    """Coverage over a zone describes that zone; an envelope that omitted it
    would read as coverage of the whole market."""
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: CountingSession()
    try:
        body = TestClient(app).get(path, params={"zone": "New Cairo"}).json()
    finally:
        app.dependency_overrides.clear()

    assert body["meta"]["zone"] == "New Cairo"
