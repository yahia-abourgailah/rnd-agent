"""Golden tests for the published arithmetic.

Every expected value below is worked out by hand, not read off the database, so
these fail when a formula changes rather than when the market does.

The digest test at the bottom is the other half: it fails when any formula's
source moves, so nobody can change a published number without deciding whether
formula_version should move with it.
"""

import hashlib
import inspect

import pytest

from api import calculations, coverage, unit_summary, whitespace
from api.calculations import (
    PRICE_BRACKETS,
    bracket_distribution,
    bracket_for,
    round_money,
    round_rate,
    share_pct,
)


class TestShare:
    def test_a_worked_example(self):
        """83 of 2666 projects = 3.1132...%, to two decimals."""
        assert share_pct(83, 2666) == 3.11

    def test_rounding_is_to_two_decimals(self):
        assert share_pct(1, 3) == 33.33

    def test_everything_is_a_hundred_percent(self):
        assert share_pct(2666, 2666) == 100.0

    def test_nothing_of_nothing_is_zero_not_full(self):
        """100% would put a full bar on an empty chart."""
        assert share_pct(0, 0) == 0.0

    def test_a_negative_whole_does_not_produce_a_negative_share(self):
        assert share_pct(5, -1) == 0.0


class TestBrackets:
    @pytest.mark.parametrize(
        ("price", "expected"),
        [
            (0, "under 5M"),
            (4_999_999, "under 5M"),
            (5_000_000, "5M–10M"),
            (9_999_999, "5M–10M"),
            (10_000_000, "10M–20M"),
            (19_999_999, "10M–20M"),
            (20_000_000, "20M–50M"),
            (49_999_999, "20M–50M"),
            (50_000_000, "50M+"),
            (356_660_000, "50M+"),
        ],
    )
    def test_boundaries_are_exact(self, price, expected):
        """Each boundary belongs to the band above it. A project at exactly 5M
        is in 5M–10M, not under 5M."""
        assert bracket_for(price) == expected

    def test_an_unpublished_price_is_excluded_not_bucketed(self):
        """A project with no price is not a cheap project."""
        assert bracket_for(None) is None

    def test_every_band_is_returned_even_when_empty(self):
        """A histogram that loses a bar between calls is unreadable."""
        rows = bracket_distribution({"under 5M": 3})

        assert [name for name, _, _ in rows] == [name for name, _ in PRICE_BRACKETS]
        assert len(rows) == 5

    def test_percentages_are_of_priced_projects_and_sum_to_a_hundred(self):
        rows = bracket_distribution({"under 5M": 1, "5M–10M": 3})

        assert [(n, pct) for _, n, pct in rows][:2] == [(1, 25.0), (3, 75.0)]
        assert round(sum(pct for _, _, pct in rows)) == 100

    def test_no_priced_projects_yields_zeroes_not_a_division_error(self):
        rows = bracket_distribution({})

        assert all(n == 0 and pct == 0.0 for _, n, pct in rows)


class TestRounding:
    def test_money_rounds_to_whole_egp(self):
        assert round_money(10_283_999.6) == 10_284_000

    def test_rates_round_to_one_decimal(self):
        assert round_rate(22.4567) == 22.5

    def test_absent_values_stay_absent(self):
        """0 would read as free, or as a zero-year payment plan."""
        assert round_money(None) is None
        assert round_rate(None) is None


class TestWhitespaceGoldens:
    def test_a_hand_computed_score(self):
        """Two zones. Best on both axes: crowd 0, value 1 ->
        0.6*(1-0) + 0.4*1 = 1.0. Worst: 0.6*0 + 0.4*0 = 0.0."""
        best = whitespace.ZoneStat("Best", None, 20, 1, 100_000_000)
        worst = whitespace.ZoneStat("Worst", None, 20, 100, 1_000_000)

        scored = {z.zone: z.opportunity_score for z in whitespace.score_zones([best, worst])}

        assert scored == {"Best": 1.0, "Worst": 0.0}

    def test_the_midpoint_of_both_axes(self):
        """crowd 0.5, value 0.5 -> 0.6*0.5 + 0.4*0.5 = 0.5."""
        stats = [
            whitespace.ZoneStat("Lo", None, 20, 0, 0),
            whitespace.ZoneStat("Mid", None, 20, 50, 50),
            whitespace.ZoneStat("Hi", None, 20, 100, 100),
        ]

        scored = {z.zone: z.opportunity_score for z in whitespace.score_zones(stats)}

        assert scored["Mid"] == 0.5


class TestCoverageGoldens:
    def test_a_hand_computed_coverage(self):
        """1574 of 2666 = 59.039...%, to one decimal. This is the figure the
        docs quote, so it is worth pinning."""
        assert coverage.coverage_pct(1574, 2666) == 59.0

    def test_freshness_boundaries(self):
        assert coverage.classify_freshness(7) == coverage.FRESH
        assert coverage.classify_freshness(8) == coverage.AGING
        assert coverage.classify_freshness(21) == coverage.AGING
        assert coverage.classify_freshness(22) == coverage.STALE


class TestUnitRollupGoldens:
    def test_price_per_sqm_is_a_hand_computed_division(self):
        rows = [
            unit_summary.UnitRow(3_000_000, 120, 3, "apartment", "finished"),
            unit_summary.UnitRow(9_000_000, 200, 4, "villa", "finished"),
        ]

        summary = unit_summary.summarise_units(rows)

        assert summary.price_per_sqm_min == 25_000.0   # 3,000,000 / 120
        assert summary.price_per_sqm_max == 45_000.0   # 9,000,000 / 200


# --------------------------------------------------------------------------- #
# The guard: a formula cannot change without someone noticing.
# --------------------------------------------------------------------------- #
#: sha256 of each formula's source. Regenerate deliberately — see the failure
#: message — and bump the endpoint's entry in envelope.FORMULA_VERSIONS in the
#: same commit if the change moves a published number.
FORMULA_DIGESTS = {
    "calculations.share_pct": "05131d0981143104",
    "calculations.bracket_for": "96226ea18e24df37",
    "calculations.bracket_distribution": "11875f335144e509",
    "calculations.round_money": "a749f12758d51e22",
    "calculations.round_rate": "4ac0226fad51ab4b",
    "calculations.hhi": "8a9ffcb217850d88",
    "calculations.classify_concentration": "1961a508f2637214",
    "calculations.price_per_sqm": "de984ae8c11042d3",
    "whitespace._score": "79a3d44cc9c9f790",
    "whitespace.classify_competition": "2108cd55640767ea",
    "coverage.coverage_pct": "210ea0e52504b5a9",
    "coverage.classify_freshness": "e7c5d51297f9eeef",
}

_FORMULAS = {
    "calculations.share_pct": calculations.share_pct,
    "calculations.bracket_for": calculations.bracket_for,
    "calculations.bracket_distribution": calculations.bracket_distribution,
    "calculations.round_money": calculations.round_money,
    "calculations.round_rate": calculations.round_rate,
    "calculations.hhi": calculations.hhi,
    "calculations.classify_concentration": calculations.classify_concentration,
    "calculations.price_per_sqm": calculations.price_per_sqm,
    "whitespace._score": whitespace._score,
    "whitespace.classify_competition": whitespace.classify_competition,
    "coverage.coverage_pct": coverage.coverage_pct,
    "coverage.classify_freshness": coverage.classify_freshness,
}


def _digest(fn) -> str:
    """Body only — a docstring or comment edit should not trip the guard, but
    every line that computes should."""
    lines = [
        line.strip()
        for line in inspect.getsource(fn).splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    body = "\n".join(lines)
    return hashlib.sha256(body.encode()).hexdigest()[:16]


@pytest.mark.parametrize("name", sorted(_FORMULAS))
def test_the_formula_has_not_changed_unnoticed(name):
    """Fails on any edit to a published formula.

    If you meant it: decide whether the change moves a number a caller has seen.
    If it does, bump that endpoint in envelope.FORMULA_VERSIONS. Either way,
    update FORMULA_DIGESTS in this file with the digest below.
    """
    actual = _digest(_FORMULAS[name])

    assert actual == FORMULA_DIGESTS[name], (
        f"{name} changed. If the arithmetic moved, bump its endpoint in "
        f"envelope.FORMULA_VERSIONS. Then set FORMULA_DIGESTS[{name!r}] = {actual!r}."
    )


def test_every_formula_is_covered_by_the_guard():
    """A new formula must be registered, or it changes silently forever."""
    assert set(_FORMULAS) == set(FORMULA_DIGESTS)


class TestConcentration:
    def test_a_monopoly_scores_one(self):
        """One developer holding everything. The whole point of the index:
        `developers` reports 1 and calls it low competition."""
        assert calculations.hhi([6]) == 1.0

    def test_an_even_split_is_one_over_n(self):
        """Ten developers with one project each: 10 x (0.1)^2 = 0.1."""
        assert calculations.hhi([1] * 10) == 0.1

    def test_a_hand_computed_skew(self):
        """15/23, 4/23, 3/23, 1/23 squared and summed = 0.4726..., to 3 dp."""
        assert calculations.hhi([15, 4, 3, 1]) == 0.474

    def test_an_empty_zone_has_no_index(self):
        """No projects is not a monopoly."""
        assert calculations.hhi([]) is None
        assert calculations.classify_concentration(None) is None

    def test_band_boundaries(self):
        assert calculations.classify_concentration(0.149) == "fragmented"
        assert calculations.classify_concentration(0.15) == "moderate"
        assert calculations.classify_concentration(0.249) == "moderate"
        assert calculations.classify_concentration(0.25) == "concentrated"

    def test_the_real_zones_that_motivated_this(self):
        """Somabay: 4 developers, which reads as open until you see the index."""
        somabay = calculations.hhi([15, 4, 3, 1])

        assert calculations.classify_concentration(somabay) == "concentrated"


class TestPricePerSqm:
    def test_a_hand_computed_division(self):
        assert calculations.price_per_sqm(3_000_000, 120) == 25_000.0

    def test_a_zero_area_yields_nothing_rather_than_dividing(self):
        """A zero area is a data error, not a free square metre."""
        assert calculations.price_per_sqm(3_000_000, 0) is None

    def test_a_missing_number_yields_nothing(self):
        assert calculations.price_per_sqm(None, 120) is None
        assert calculations.price_per_sqm(3_000_000, None) is None
