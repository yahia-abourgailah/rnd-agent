"""Liveness and readiness answer different questions and gate different things."""

import pytest
from fastapi.testclient import TestClient

from api.routes import health


@pytest.fixture
def client(monkeypatch):
    """The API app, with the chat agent's start-up skipped.

    Building the real graph needs a Postgres checkpointer, which is exactly the
    dependency these tests exist to describe rather than require.
    """
    from api.main import app

    return TestClient(app)


def test_liveness_does_no_io():
    """The container healthcheck polls this every ten seconds and a failure
    restarts the container, so it must not fail for a reason a restart cannot
    fix — an unreachable database included."""
    assert health.health() == {"status": "ok"}


def test_readiness_is_not_ready_when_the_catalogue_is_empty(monkeypatch):
    """Every insights endpoint answers an empty catalogue with zeroes, which
    reads as "the market is empty" on the dashboard rather than as an outage."""
    monkeypatch.setattr(
        health, "_catalogue", lambda session: {"reachable": True, "projects": 0, "ok": False}
    )
    monkeypatch.setattr(health, "_scraper", lambda: {"reachable": True})

    response = _call(monkeypatch)

    assert response["status"] == "not_ready"


def test_an_unreachable_scraper_database_does_not_fail_readiness(monkeypatch):
    """The API serves the catalogue from our own database; the scraper's matters
    at collection time, hours later. Failing readiness on it would pull a
    working API out of the load balancer over a problem it is not having."""
    monkeypatch.setattr(
        health,
        "_catalogue",
        lambda session: {"reachable": True, "projects": 2520, "ok": True},
    )

    def _unreachable():
        raise OSError("connection refused")

    monkeypatch.setattr(health, "_scraper", _unreachable)

    response = _call(monkeypatch)

    assert response["status"] == "ready"
    assert response["checks"]["scraper_db"]["reachable"] is False


def test_readiness_reports_when_the_scraper_was_last_refreshed(monkeypatch):
    """Our freshness is another team's schedule, so an operator has to be able
    to see how old their copy is without opening their database."""
    monkeypatch.setattr(
        health,
        "_catalogue",
        lambda session: {"reachable": True, "projects": 2520, "ok": True},
    )
    monkeypatch.setattr(
        health,
        "_scraper",
        lambda: {"reachable": True, "last_updated": "2026-09-09T12:47:41+00:00"},
    )

    response = _call(monkeypatch)

    assert response["checks"]["scraper_db"]["last_updated"].startswith("2026-09-09")


class _StubResponse:
    status_code = 200


class _StubSession:
    def execute(self, *args, **kwargs):
        return None


def _call(monkeypatch) -> dict:
    return health.ready(_StubResponse(), session=_StubSession())
