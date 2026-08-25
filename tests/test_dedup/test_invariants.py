"""Dedup invariants, each shown to fail on deliberately corrupted input.

Canonicalisation is load-bearing: every insight endpoint filters on
canonical_id, so a broken link changes published numbers without raising
anything. A check that has never been seen to fail proves nothing, so every
case here corrupts the data first.
"""

import uuid

from dedup.invariants import (
    DEVELOPER_DRIFT_TOLERANCE,
    PROJECT_DRIFT_TOLERANCE,
    chained_links,
    dangling_links,
    drift,
    partition_holds,
    self_links,
)

A, B, C = (uuid.UUID(int=i) for i in (1, 2, 3))


def test_a_healthy_catalogue_reports_nothing():
    rows = [(A, None), (B, A), (C, None)]

    assert dangling_links(rows) == []
    assert chained_links(rows) == []
    assert self_links(rows) == []


def test_a_link_to_a_missing_row_is_caught():
    missing = uuid.UUID(int=99)

    violations = dangling_links([(A, None), (B, missing)])

    assert len(violations) == 1
    assert violations[0].invariant == "dangling_canonical"
    # Both ends named: the row to go fix, and what it points at.
    assert str(B) in violations[0].detail
    assert str(missing) in violations[0].detail


def test_a_chain_of_two_hops_is_caught():
    """B -> A and A -> C: following chains at read time would hide the
    regression, so they are refused instead."""
    violations = chained_links([(A, C), (B, A), (C, None)])

    assert len(violations) == 1
    assert violations[0].invariant == "canonical_chain"


def test_a_row_pointing_at_itself_is_caught():
    violations = self_links([(A, A)])

    assert violations[0].invariant == "self_canonical"


def test_the_partition_must_account_for_every_row():
    assert partition_holds("projects", total=100, canonical=60, duplicates=40) == []

    violations = partition_holds("projects", total=100, canonical=60, duplicates=39)

    assert violations[0].invariant == "partition_mismatch"
    assert "!= 100" in violations[0].detail


def test_drift_within_tolerance_is_silent():
    """Property Finder moved 1348 -> 1354 between real runs; that is normal."""
    assert drift("property_finder", 1348, 1354, PROJECT_DRIFT_TOLERANCE) == []


def test_a_collapse_is_flagged():
    """The failure this exists for: a scrape that half-worked and persisted."""
    violations = drift("property_finder", 1354, 600, PROJECT_DRIFT_TOLERANCE)

    assert violations[0].invariant == "count_drift"
    assert "-55.7%" in violations[0].detail


def test_a_sudden_doubling_is_flagged_too():
    """Not only losses — a source duplicating its feed is equally wrong."""
    violations = drift("nawy", 1000, 2000, PROJECT_DRIFT_TOLERANCE)

    assert violations[0].invariant == "count_drift"
    assert "+100.0%" in violations[0].detail


def test_developers_tolerate_more_movement_than_projects():
    """A developer's project count is smaller and noisier, so the same swing is
    a violation for projects and not for developers."""
    change = [1000, 1200]  # +20%

    assert drift("x", *change, PROJECT_DRIFT_TOLERANCE) != []
    assert drift("x", *change, DEVELOPER_DRIFT_TOLERANCE) == []


def test_a_first_run_has_nothing_to_drift_from():
    """No previous run must not read as a 100% collapse."""
    assert drift("nawy", 0, 1835, PROJECT_DRIFT_TOLERANCE) == []


def test_a_violation_reads_as_a_log_line():
    violations = drift("nawy", 1000, 100, PROJECT_DRIFT_TOLERANCE)

    assert str(violations[0]).startswith("count_drift: nawy moved -90.0%")
