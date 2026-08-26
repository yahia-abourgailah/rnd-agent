"""Every insights response carries its own scope, coverage and age.

Stubbed at the session so the contract is provable without a database: what
matters here is that no endpoint can be added or changed in a way that drops the
envelope, not what any particular number is.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.envelope import FORMULA_VERSIONS
from api.main import app
from api.security import require_api_key


class FakeResult:
    def all(self):
        return []

    def one(self):
        return (None, None)


class FakeSession:
    """Answers every count with a fixed number and every row query with nothing.

    scalar() drives both the scoped total and the included count, so coverage
    lands at 100% — the envelope's *presence and shape* is what is under test.
    """

    def scalar(self, stmt):
        # The one scalar that is not a count. A stub returning 100 here fed an
        # int where a timestamp belongs, which is the state of a database that
        # has been migrated but never collected.
        if "max(availability.snapshot_at)" in str(stmt):
            return None
        return 100

    def scalars(self, stmt):
        return FakeResult()

    def execute(self, stmt):
        return FakeResult()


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


#: Parameters an endpoint requires before it will answer at all. Supplied by
#: the parametrised tests so a required argument does not read as a missing
#: envelope.
REQUIRED_PARAMS = {"/insights/product-gaps": {"zone": "New Cairo"}}

#: /comparable-zones answers 404 unless the requested zone exists in the data,
#: which an empty stub cannot arrange. Its envelope is covered in
#: test_comparable_zones.py against a session that returns a real profile.
NEEDS_REAL_DATA = {"/insights/comparable-zones"}

#: Describes the API rather than the data, so it carries no envelope and no
#: formula version — there is no scoped set to report on.
NOT_A_METRIC = {"/insights/glossary"}


def _envelope_paths() -> list[str]:
    return [
        p for p in _insights_paths() if p not in NEEDS_REAL_DATA | NOT_A_METRIC
    ]


def _required(path: str) -> dict:
    return dict(REQUIRED_PARAMS.get(path, {}))


@pytest.fixture
def client():
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: FakeSession()
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_all_insights_endpoints_are_covered():
    """A new endpoint must not slip past the parametrised tests below.

    Eleven paths: nine calculations, /market-share as a deprecated alias of
    /listing-share, and /glossary, which describes the others rather than
    computing anything.
    """
    paths = _insights_paths()

    assert len(paths) == 11
    assert "/insights/market-share" in paths
    assert "/insights/listing-share" in paths
    assert "/insights/product-gaps" in paths
    assert "/insights/comparable-zones" in paths
    assert "/insights/glossary" in paths


@pytest.mark.parametrize("path", _envelope_paths())
def test_every_insights_response_carries_an_envelope(client, path):
    response = client.get(path, params=_required(path))

    assert response.status_code == 200, response.text
    meta = response.json()["meta"]
    assert meta["scoped_projects"] == 100
    assert meta["universe"] == "projects listed on Nawy or Property Finder"
    assert meta["freshness"] in {"fresh", "aging", "stale", "unknown"}


@pytest.mark.parametrize("path", _envelope_paths())
def test_every_endpoint_declares_a_formula_version(client, path):
    """So a moved number can be told apart from a moved market."""
    version = client.get(path, params=_required(path)).json()["meta"]["formula_version"]

    assert version in FORMULA_VERSIONS.values()
    assert version.endswith("-v1")


@pytest.mark.parametrize("path", _envelope_paths())
def test_the_envelope_reports_the_dedup_setting_it_ran_under(client, path):
    """Two charts disagreeing is expected when one deduped and one did not; the
    envelope is where a reader finds that out."""
    assert (
        client.get(path, params=_required(path) | {"dedup": "false"})
        .json()["meta"]["dedup"]
        is False
    )
    assert client.get(path, params=_required(path)).json()["meta"]["dedup"] is True


def test_no_snapshots_reports_unknown_freshness_not_stale(client):
    """The fake session returns no snapshot timestamp, which is the state of a
    freshly-migrated database — nothing has gone off, nothing was collected."""
    meta = client.get("/insights/zones").json()["meta"]

    assert meta["captured_at"] is None
    assert meta["data_age_days"] is None
    assert meta["freshness"] == "unknown"


def test_a_source_filter_narrows_the_stated_universe(client):
    meta = client.get("/insights/zones", params={"source": "nawy"}).json()["meta"]

    assert meta["universe"] == "projects listed on nawy"
    assert meta["source"] == "nawy"


def test_market_share_reports_the_zone_it_was_scoped_to(client):
    """The only insights endpoint taking a zone, so the only one whose envelope
    can name one."""
    meta = client.get("/insights/market-share", params={"zone": "New Cairo"}).json()["meta"]

    assert meta["zone"] == "New Cairo"


def test_every_formula_version_maps_to_a_live_endpoint():
    """A version left behind by a deleted endpoint is a stale claim about a
    calculation nobody runs."""
    paths = {
        p.rsplit("/", 1)[-1]
        for p in _insights_paths()
        if p not in NOT_A_METRIC
    }

    assert set(FORMULA_VERSIONS) == paths
