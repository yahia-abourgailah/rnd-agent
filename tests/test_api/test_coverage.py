"""The response envelope: what an endpoint counted, what it dropped, how old it is.

Kept pure so freshness does not depend on when the suite runs. The awkward
cases are all about absence — no snapshots at all, and an empty scope — because
both have a plausible-looking wrong answer.
"""

from datetime import UTC, datetime

from api.coverage import (
    AGING,
    FRESH,
    STALE,
    UNKNOWN,
    build_meta,
    classify_freshness,
    coverage_pct,
    data_age_days,
)

NOW = datetime(2026, 8, 18, 12, 0, tzinfo=UTC)


def _at(day: int) -> datetime:
    return datetime(2026, 8, day, 12, 0, tzinfo=UTC)


def test_age_counts_whole_days_since_the_last_snapshot():
    assert data_age_days(_at(11), NOW) == 7


def test_no_snapshot_has_no_age_rather_than_an_age_of_zero():
    """Zero would read as 'collected today', which is the opposite of the truth."""
    assert data_age_days(None, NOW) is None


def test_a_snapshot_from_the_future_is_clamped_to_zero():
    """Clock skew between the collector and the API should not produce a
    negative age that renders as a nonsense label."""
    assert data_age_days(_at(19), NOW) == 0


def test_freshness_bands():
    assert classify_freshness(0) == FRESH
    assert classify_freshness(7) == FRESH
    assert classify_freshness(8) == AGING
    assert classify_freshness(21) == AGING
    assert classify_freshness(22) == STALE


def test_absent_history_is_unknown_not_stale():
    """Nothing has gone off; nothing has been collected. Different problems,
    different fixes."""
    assert classify_freshness(None) == UNKNOWN


def test_coverage_is_the_included_share_of_the_scope():
    assert coverage_pct(1573, 2666) == 59.0


def test_an_empty_scope_reports_no_coverage_rather_than_full():
    """0/0 as 100% would put a 'complete' label on an empty chart."""
    assert coverage_pct(0, 0) == 0.0


def test_the_envelope_explains_the_gap_between_scope_and_included():
    meta = build_meta(
        scoped=2666,
        included=1573,
        reasons={"min_price is null": 1093},
        captured_at=_at(17),
        now=NOW,
        formula_version="price-distribution-v1",
        dedup=True,
    )

    assert meta.excluded == 1093
    assert meta.coverage_pct == 59.0
    assert meta.exclusion_reasons == {"min_price is null": 1093}
    assert meta.freshness == FRESH


def test_reasons_that_excluded_nothing_are_left_out():
    """A reason with a count of zero is noise, and invites a caption explaining
    an exclusion that did not happen."""
    meta = build_meta(
        scoped=10,
        included=10,
        reasons={"min_price is null": 0},
        captured_at=_at(17),
        now=NOW,
        formula_version="v1",
        dedup=True,
    )

    assert meta.exclusion_reasons == {}


def test_a_source_filter_narrows_the_stated_universe():
    """'The market' means both sources; one source is a different population and
    the envelope should not claim otherwise."""
    meta = build_meta(
        scoped=1835,
        included=1835,
        captured_at=_at(17),
        now=NOW,
        formula_version="v1",
        dedup=True,
        source="nawy",
    )

    assert meta.universe == "projects listed on nawy"


def test_included_above_scope_never_reports_negative_exclusions():
    """A guard, not an expected case: property-mix counts (project, type) pairs,
    so a future caller passing that as `included` must not produce -400 excluded."""
    meta = build_meta(
        scoped=100,
        included=140,
        captured_at=_at(17),
        now=NOW,
        formula_version="v1",
        dedup=True,
    )

    assert meta.excluded == 0
