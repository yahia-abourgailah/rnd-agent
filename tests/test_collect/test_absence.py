"""A run may only retire what it missed when it actually covered the source.

The failure being guarded is not hypothetical: a Nawy run that returns 1,500 of
1,835 projects passes the collector's sanity floor, so without this the sweep
that followed it would withdraw 335 live projects and every insights endpoint
would report a market that shrank overnight.
"""

import pytest

from collect.absence import AbsenceReport, Coverage, decide

TOLERANCE = 0.05


@pytest.mark.parametrize(
    ("existing", "touched", "expected"),
    [(1835, 1835, 0.0), (1835, 1744, pytest.approx(0.0496, abs=1e-4)), (100, 0, 1.0)],
)
def test_shortfall_is_the_share_the_run_did_not_reach(existing, touched, expected):
    assert Coverage(existing=existing, touched=touched).shortfall == expected


def test_a_run_that_touched_more_than_the_catalogue_holds_is_not_negative():
    """New rows land in both counts, so touched can exceed the live total."""
    assert Coverage(existing=10, touched=12).shortfall == 0.0


def test_a_complete_run_may_retire_what_it_missed():
    decision = decide(Coverage(existing=1835, touched=1800), TOLERANCE)

    assert decision.retire
    assert decision.reason is None


def test_a_truncated_run_may_not():
    decision = decide(Coverage(existing=1835, touched=1500), TOLERANCE)

    assert not decision.retire
    assert "1500 of 1835" in decision.reason


def test_the_skip_says_how_far_short_it_fell():
    """A silent skip would be as bad as a silent delete."""
    decision = decide(Coverage(existing=1835, touched=1500), TOLERANCE)

    assert "18.3% short" in decision.reason
    assert "tolerance 5.0%" in decision.reason


def test_a_source_collected_for_the_first_time_is_not_a_shortfall():
    """Nothing to retire and nothing to protect."""
    decision = decide(Coverage(existing=0, touched=1835), TOLERANCE)

    assert decision.retire
    assert decision.shortfall == 0.0


def test_a_source_that_publishes_no_units_does_not_block_its_projects():
    """Property Finder contributes no units, so its unit coverage is always
    zero. One shared verdict would either stop its projects being swept or let
    a zero-coverage run retire every unit."""
    report = AbsenceReport(
        source="property_finder",
        projects=decide(Coverage(existing=1354, touched=1354), TOLERANCE),
        units=decide(Coverage(existing=200, touched=0), TOLERANCE),
        retired_projects=12,
    )

    assert report.projects.retire
    assert not report.units.retire
    assert report.skipped
