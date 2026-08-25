"""Renamed fields, served under both names for one release.

Several fields described something other than what they held. "market share"
counts listings, not sales or revenue, so it measured presence and was read as
size. Zone `median_price` is a median of *entry* prices — each project's
cheapest unit — not of what a home in that zone costs.

The migration guarantee is that old and new carry identical values, so a client
can switch field by field without a coordinated release.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.envelope import DEPRECATED_FIELDS, FORMULA_VERSIONS
from api.main import app
from api.security import require_api_key


class Row:
    """One aggregate row, shaped like what each endpoint's SELECT returns.

    Supports both access styles SQLAlchemy rows do: whitespace reads
    `row.projects` by label before unpacking positionally, so a stub that only
    iterates fails there and nowhere else.
    """

    def __init__(self, *values, **labelled):
        self._values = values or tuple(labelled.values())
        self.__dict__.update(labelled)

    def __iter__(self):
        return iter(self._values)


class FakeResult:
    def __init__(self, rows=()):
        self._rows = list(rows)

    def all(self):
        return self._rows

    def one(self):
        return (None, None)


class FakeSession:
    """Returns one plausible row per endpoint so the renamed fields are populated.

    The rows are shaped for each endpoint's *main* query. /zones also issues two
    supporting queries — per-developer counts for HHI, and unit prices per sqm —
    whose rows have a different shape, so those get nothing rather than the main
    rows unpacked into the wrong arity.
    """

    #: Fragments identifying the supporting queries, matched on compiled SQL.
    _SUPPORTING = ("projects.developer_id, count", "units.price")

    def __init__(self, rows=()):
        self._rows = rows

    def scalar(self, stmt):
        if "max(availability.snapshot_at)" in str(stmt):
            return None
        return 100

    def scalars(self, stmt):
        return FakeResult()

    def execute(self, stmt):
        sql = str(stmt).lower()
        if any(fragment in sql for fragment in self._SUPPORTING):
            return FakeResult()
        return FakeResult(self._rows)


def _client(rows=()):
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: FakeSession(rows)
    return TestClient(app)


@pytest.fixture(autouse=True)
def _clear():
    yield
    app.dependency_overrides.clear()


def test_listing_share_serves_both_names_with_the_same_value():
    rows = [Row("11111111-1111-1111-1111-111111111111", "Palm Hills", 25)]

    row = _client(rows).get("/insights/listing-share").json()["results"][0]

    assert row["listing_share_pct"] == row["market_share_pct"] == 25.0


def test_the_old_market_share_path_still_answers():
    """A dashboard mid-migration must not 404."""
    rows = [Row("11111111-1111-1111-1111-111111111111", "Palm Hills", 25)]

    response = _client(rows).get("/insights/market-share")

    assert response.status_code == 200
    assert response.json()["results"][0]["listing_share_pct"] == 25.0


def test_the_old_path_is_marked_deprecated_in_the_schema():
    """So a generated client warns rather than silently pinning the old name."""

    def walk(router):
        found = []
        for route in getattr(router, "routes", []):
            if isinstance(route, APIRoute):
                found.append(route)
            elif hasattr(route, "original_router"):
                found.extend(walk(route.original_router))
        return found

    by_path = {r.path: r for r in walk(app)}

    assert by_path["/insights/market-share"].deprecated is True
    assert not by_path["/insights/listing-share"].deprecated


def test_zone_prices_serve_both_names_with_the_same_values():
    rows = [Row("New Cairo", "Cairo", 523, 202, 102, 1_800_000.0, 10_284_000.0, 356_660_000.0)]

    row = _client(rows).get("/insights/zones").json()["results"][0]

    assert row["lowest_entry_price"] == row["min_price"] == 1_800_000
    assert row["median_entry_price"] == row["median_price"] == 10_284_000
    assert row["highest_entry_price"] == row["max_price"] == 356_660_000


def test_price_distribution_names_its_narrowed_denominator():
    """`total_projects` read as the catalogue; it is only the priced part of it."""
    rows = [Row("under 5M", 40), Row("5M–10M", 60)]

    body = _client(rows).get("/insights/price-distribution").json()

    assert body["projects_with_price"] == body["total_projects"] == 100


def test_whitespace_serves_both_median_names():
    rows = [
        Row(
            zone="Ras El Hekma",
            city="Matrouh",
            projects=180,
            developers=41,
            median_price=12_400_000.0,
        )
    ]

    row = _client(rows).get("/insights/whitespace").json()["results"][0]

    assert row["median_entry_price"] == row["median_price"] == 12_400_000


@pytest.mark.parametrize("endpoint", sorted(DEPRECATED_FIELDS))
def test_the_response_advertises_its_own_deprecations(endpoint):
    """A client should discover the migration from the payload, not a changelog."""
    body = _client().get(f"/insights/{endpoint}").json()

    assert body["meta"]["deprecated_fields"] == DEPRECATED_FIELDS[endpoint]


def test_an_endpoint_with_nothing_renamed_advertises_nothing():
    assert _client().get("/insights/property-mix").json()["meta"]["deprecated_fields"] == {}


def test_every_deprecated_entry_belongs_to_a_live_endpoint():
    """A rename table outliving its endpoint is a claim about nothing."""
    assert set(DEPRECATED_FIELDS) <= set(FORMULA_VERSIONS)


def test_renaming_did_not_bump_the_formula_version():
    """The arithmetic is unchanged. A version bump here would send readers
    looking for a calculation change that never happened."""
    assert FORMULA_VERSIONS["listing-share"] == FORMULA_VERSIONS["market-share"]
    assert _client().get("/insights/zones").json()["meta"]["formula_version"] == "zones-v1"
