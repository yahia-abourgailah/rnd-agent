"""The /comparable-zones endpoint, against a session that returns real profiles.

Excluded from the shared parametrised envelope tests because it answers 404
unless the requested zone exists, which an empty stub cannot arrange. The fake
here returns different rows per query rather than the same rows for all — the
mistake that hid a shape mismatch three times in this codebase.
"""

import pytest
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.main import app
from api.security import require_api_key

#: (zone, projects, median_price, median_delivery_year)
PROFILES = [
    ("New Cairo", 523, 10_284_000.0, 2028.0),
    ("Sheikh Zayed", 266, 11_000_000.0, 2028.0),
    ("Cheap Zone", 60, 4_000_000.0, 2028.0),
    ("Far Zone", 40, 90_000_000.0, 2033.0),
]

#: (zone, developer_id, projects) — the HHI input.
SHARES = [(zone, f"dev-{i}", n // 2) for i, (zone, n, *_ ) in enumerate(PROFILES)]

#: (zone, property_type, count) — the product mix.
MIX = [(zone, "apartment", 6) for zone, *_ in PROFILES] + [
    (zone, "villa", 4) for zone, *_ in PROFILES
]


class Result:
    def __init__(self, rows):
        self._rows = rows

    def all(self):
        return self._rows

    def one(self):
        return (None, None)


class ProfileSession:
    """Answers each of the endpoint's queries with rows of the right shape."""

    def scalar(self, stmt):
        if "max(availability.snapshot_at)" in str(stmt):
            return None
        return 100

    def scalars(self, stmt):
        return Result([])

    def execute(self, stmt):
        sql = str(stmt).lower()
        if "projects.developer_id, count" in sql:
            return Result(SHARES)
        if "property_type" in sql and "unnest" in sql:
            return Result(MIX)
        return Result(PROFILES)


@pytest.fixture
def client():
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: ProfileSession()
    yield TestClient(app)
    app.dependency_overrides.clear()


def _get(client, **params):
    return client.get("/insights/comparable-zones", params=params)


def test_an_unknown_zone_is_a_404_naming_where_to_find_names(client):
    response = _get(client, zone="Atlantis")

    assert response.status_code == 404
    assert "/insights/zones" in response.json()["detail"]


def test_the_reference_zone_is_echoed_and_never_compared_with_itself(client):
    body = _get(client, zone="New Cairo").json()

    assert body["zone"] == "New Cairo"
    assert "New Cairo" not in [row["zone"] for row in body["results"]]


def test_the_zone_name_is_matched_case_insensitively(client):
    """A caller typing a zone by hand should not need its exact casing."""
    assert _get(client, zone="new cairo").status_code == 200


def test_the_closest_zone_ranks_first(client):
    """Sheikh Zayed is within 10% on price and identical elsewhere; Far Zone is
    nine times the price and five years further out."""
    rows = _get(client, zone="New Cairo").json()["results"]

    assert rows[0]["zone"] == "Sheikh Zayed"
    assert rows[0]["similarity"] > rows[-1]["similarity"]


def test_every_row_shows_the_scores_behind_its_ranking(client):
    """So the weighting can be argued with rather than trusted."""
    row = _get(client, zone="New Cairo").json()["results"][0]

    assert set(row["scores"]) >= {"product_mix", "price", "concentration"}


def test_the_price_ratio_says_which_zone_is_cheaper(client):
    rows = {r["zone"]: r for r in _get(client, zone="New Cairo").json()["results"]}

    assert rows["Cheap Zone"]["price_ratio"] < 1
    assert rows["Far Zone"]["price_ratio"] > 1


def test_cheaper_only_drops_the_more_expensive_zones(client):
    """The 'but cheaper' half of the question, answered directly."""
    rows = _get(client, zone="New Cairo", cheaper_only="true").json()["results"]

    assert rows
    assert all(row["price_ratio"] < 1 for row in rows)


def test_the_response_carries_an_envelope(client):
    meta = _get(client, zone="New Cairo").json()["meta"]

    assert meta["zone"] == "New Cairo"
    assert meta["formula_version"] == "comparable-zones-v1"


def test_the_note_warns_that_resemblance_is_not_substitutability(client):
    note = _get(client, zone="New Cairo").json()["note"]

    assert "not substitutability" in note
