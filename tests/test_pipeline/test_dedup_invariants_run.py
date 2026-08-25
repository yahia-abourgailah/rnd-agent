"""Dedup runs its own invariants, and says so when they fail.

A check that only runs in CI cannot see the live catalogue. These assert that
the flow calls it and surfaces the result, so a broken run is loud rather than
a green log line above wrong numbers.
"""

import pytest

from dedup.invariants import Violation
from pipeline.flows import dedup_catalogue


@pytest.fixture
def stubbed(monkeypatch):
    """Everything dedup writes, stubbed — this is about the check, not the merge."""
    for name, value in (
        ("all_developers", []),
        ("all_projects_for_dedup", []),
        ("all_areas_for_dedup", []),
    ):
        monkeypatch.setattr(f"pipeline.flows.repo.{name}", lambda *a, _v=value, **k: _v)
    for name in ("set_developer_canonicals", "set_project_canonicals", "set_area_canonicals"):
        monkeypatch.setattr(f"pipeline.flows.repo.{name}", lambda *a, **k: None)
    monkeypatch.setattr("pipeline.flows.repo.remap_projects_to_canonical_developers", lambda: 0)
    return monkeypatch


def test_a_sound_catalogue_reports_no_violations(stubbed):
    stubbed.setattr("pipeline.flows.check_dedup", lambda: [])

    assert dedup_catalogue()["violations"] == []


def test_a_violation_is_returned_not_swallowed(stubbed):
    """The run still completes — dedup is recomputed from scratch each time, so
    stopping mid-way would leave the catalogue worse than finishing does."""
    stubbed.setattr(
        "pipeline.flows.check_dedup",
        lambda: [Violation("canonical_chain", "2 rows chained", 2)],
    )

    result = dedup_catalogue()

    assert result["violations"] == ["canonical_chain: 2 rows chained"]


def test_violations_are_logged_at_error(stubbed, caplog):
    """So a scheduler watching stderr sees it without parsing the return value."""
    stubbed.setattr(
        "pipeline.flows.check_dedup",
        lambda: [Violation("dangling_canonical", "1 row dangling")],
    )

    with caplog.at_level("ERROR"):
        dedup_catalogue()

    assert any("invariant_violation" in r.message for r in caplog.records)
