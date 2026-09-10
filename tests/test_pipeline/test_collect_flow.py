"""The flow is the only place that writes, so this is where "refuses to persist
a bad run" is proven."""

from datetime import UTC, datetime

import pytest

from collect.absence import Coverage
from collect.base import CollectionResult
from collect.report import StopReason
from models import Project
from pipeline.flows import collect_source


class StubCollector:
    name = "stub"
    min_projects = 5

    def __init__(self, project_count, **kwargs):
        self.project_count = project_count
        self.kwargs = kwargs

    async def collect(self):
        return CollectionResult(
            source=self.name,
            developers=[],
            areas=[],
            projects=[
                Project(source="stub", source_id=str(i), name=f"P{i}", min_price=1.0)
                for i in range(self.project_count)
            ],
            units=[],
            fetched_at=datetime.now(UTC),
        )


@pytest.fixture
def writes(monkeypatch):
    recorded = []
    for name in (
        "upsert_developers",
        "upsert_areas",
        "upsert_projects",
        "upsert_units",
        "upsert_amenities",
        "link_project_amenities",
        "save_availability",
    ):
        monkeypatch.setattr(
            f"pipeline.flows.repo.{name}",
            lambda *a, _n=name, **k: recorded.append(_n) or {},
        )
    # Reads the previous run's snapshots; stubbed so the flow tests need no
    # database. Individual tests override it to stage a disappearance.
    monkeypatch.setattr(
        "pipeline.flows.repo.listed_project_source_ids", lambda source: set()
    )
    # The absence sweep's reads. Stubbed for the same reason: this file is
    # about what the flow decides, and a test that only passes where someone
    # has a populated Postgres is a test CI cannot run.
    monkeypatch.setattr("pipeline.flows.repo.catalog_now", lambda: datetime.now(UTC))
    monkeypatch.setattr(
        "pipeline.flows.repo.coverage_for",
        lambda table, source, run_started_at: Coverage(existing=10, touched=10),
    )
    monkeypatch.setattr(
        "pipeline.flows.repo.retire_absent",
        lambda table, source, run_started_at: 0,
    )
    return recorded


@pytest.fixture
def snapshots(monkeypatch, writes):
    """The snapshots handed to save_availability, so delistings are inspectable."""
    captured = []

    def _capture(rows, project_map):
        captured.extend(rows)
        return len(rows)

    monkeypatch.setattr("pipeline.flows.repo.save_availability", _capture)

    def _previously_listed(*source_ids):
        monkeypatch.setattr(
            "pipeline.flows.repo.listed_project_source_ids",
            lambda source: set(source_ids),
        )
        return captured

    return _previously_listed


@pytest.fixture
def register(monkeypatch):
    built = {}

    def _register(project_count, collector_class=StubCollector):
        def factory(**kwargs):
            built["kwargs"] = kwargs
            return collector_class(project_count, **kwargs)

        factory.name = collector_class.name
        factory.min_projects = collector_class.min_projects
        monkeypatch.setattr("pipeline.flows.get_collector_class", lambda name: factory)
        return built

    return _register


async def test_a_healthy_run_persists(register, writes):
    register(10)

    report = await collect_source("stub")

    assert report.stop_reason is StopReason.COMPLETE
    assert "upsert_projects" in writes
    assert "save_availability" in writes


async def test_a_run_below_the_floor_writes_nothing(register, writes):
    """A truncated scrape that persists is worse than one that raises."""
    register(2)

    report = await collect_source("stub")

    assert report.stop_reason is StopReason.BELOW_FLOOR
    assert writes == []


async def test_dry_run_writes_nothing_even_when_healthy(register, writes):
    register(10)

    report = await collect_source("stub", dry_run=True)

    assert report.stop_reason is StopReason.COMPLETE
    assert writes == []


async def test_a_fetch_error_is_reported_not_raised(register, writes):
    """One source failing must not take down the others."""

    class Broken(StubCollector):
        async def collect(self):
            raise TimeoutError("upstream gone")

    register(0, collector_class=Broken)

    report = await collect_source("stub")

    assert report.stop_reason is StopReason.FETCH_ERROR
    assert "TimeoutError" in report.message
    assert writes == []


async def test_the_limit_reaches_the_collector(register, writes):
    """--limit is the smoke test everyone runs first. A flow that dropped it
    would quietly collect the whole catalogue instead."""
    built = register(10)

    await collect_source("stub", limit=5)

    assert built["kwargs"] == {"limit": 5}


async def test_a_full_run_closes_out_projects_the_source_dropped(register, snapshots):
    """The source listed 0-9 last time and 0-9 plus nothing new now, but 99 has
    gone: it must get an is_listed=False row rather than simply no row."""
    register(10)
    captured = snapshots("3", "99")

    await collect_source("stub")

    delisted = [s for s in captured if not s.is_listed]
    assert [s.project_source_id for s in delisted] == ["99"]


async def test_a_limited_run_never_delists(register, snapshots):
    """--limit collects an arbitrary slice, so everything it did not reach would
    look withdrawn. Thousands of false delistings would be unrecoverable."""
    register(10)
    captured = snapshots("3", "99")

    await collect_source("stub", limit=5)

    assert [s for s in captured if not s.is_listed] == []


async def test_a_run_below_the_floor_delists_nothing(register, snapshots):
    """A truncated scrape looks exactly like a mass withdrawal."""
    register(2)
    captured = snapshots("3", "99")

    await collect_source("stub")

    assert captured == []
