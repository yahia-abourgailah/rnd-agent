"""Comparable zones — "what is like New Cairo but cheaper".

The awkward cases are all about absence: a zone with no published prices, or no
delivery dates, must not be scored as maximally *dissimilar* on that dimension.
It is not comparable there, which is a different thing.
"""

import pytest

from api.similarity import (
    MAX_DELIVERY_GAP_YEARS,
    MAX_PRICE_RATIO,
    ZoneProfile,
    compare,
    concentration_similarity,
    cosine,
    delivery_similarity,
    price_similarity,
)


def _profile(zone="Z", price=10_000_000, mix=None, hhi=0.05, year=2028, projects=50):
    return ZoneProfile(
        zone=zone,
        projects=projects,
        median_entry_price=price,
        product_mix=mix if mix is not None else {"apartment": 0.6, "villa": 0.4},
        hhi=hhi,
        median_delivery_year=year,
    )


class TestProductMix:
    def test_identical_mixes_score_one(self):
        mix = {"apartment": 0.5, "villa": 0.5}

        assert cosine(mix, mix) == 1.0

    def test_disjoint_mixes_score_zero(self):
        assert cosine({"apartment": 1.0}, {"chalet": 1.0}) == 0.0

    def test_an_empty_mix_is_not_comparable(self):
        """No products is not "sells different things"."""
        assert cosine({}, {"villa": 1.0}) is None


class TestPrice:
    def test_the_same_median_scores_one(self):
        assert price_similarity(10_000_000, 10_000_000) == 1.0

    def test_a_ratio_beyond_the_cap_scores_zero(self):
        """30M against 10M is not an alternative to it."""
        assert price_similarity(10_000_000, 10_000_000 * MAX_PRICE_RATIO) == 0.0

    def test_similarity_is_a_ratio_not_a_difference(self):
        """5M vs 10M is the same gulf as 50M vs 100M; a difference would call
        the first pair close and the second distant."""
        assert price_similarity(5_000_000, 10_000_000) == price_similarity(
            50_000_000, 100_000_000
        )

    def test_direction_does_not_matter(self):
        assert price_similarity(5_000_000, 10_000_000) == price_similarity(
            10_000_000, 5_000_000
        )

    def test_an_unpriced_zone_is_not_comparable(self):
        assert price_similarity(None, 10_000_000) is None


class TestConcentrationAndDelivery:
    def test_equal_concentration_scores_one(self):
        assert concentration_similarity(0.3, 0.3) == 1.0

    def test_a_monopoly_against_a_fragmented_zone_scores_near_zero(self):
        assert concentration_similarity(1.0, 0.01) == pytest.approx(0.01)

    def test_the_same_delivery_year_scores_one(self):
        assert delivery_similarity(2028, 2028) == 1.0

    def test_horizons_far_apart_score_zero(self):
        assert delivery_similarity(2026, 2026 + MAX_DELIVERY_GAP_YEARS) == 0.0

    def test_missing_dates_are_not_comparable(self):
        assert delivery_similarity(None, 2028) is None


class TestCompare:
    def test_the_closest_zone_ranks_first(self):
        reference = _profile("Ref")
        near = _profile("Near", price=11_000_000)
        far = _profile("Far", price=28_000_000, mix={"chalet": 1.0}, hhi=0.9, year=2032)

        ranked = compare(reference, [far, near])

        assert [row.zone for row in ranked] == ["Near", "Far"]
        assert ranked[0].similarity > ranked[1].similarity

    def test_the_reference_zone_is_not_compared_with_itself(self):
        reference = _profile("Ref")

        assert compare(reference, [reference]) == []

    def test_the_price_ratio_answers_the_cheaper_half_of_the_question(self):
        """A similarity score alone cannot say which zone is the cheaper one."""
        ranked = compare(_profile("Ref", price=10_000_000), [_profile("Cheap", price=6_000_000)])

        assert ranked[0].price_ratio == 0.6

    def test_an_incomparable_dimension_is_dropped_not_scored_zero(self):
        """A zone with no delivery dates must not be pushed down the ranking for
        it — the remaining dimensions are renormalised instead."""
        reference = _profile("Ref")
        no_dates = _profile("NoDates", year=None)

        ranked = compare(reference, [no_dates])

        assert "delivery" not in ranked[0].scores
        assert ranked[0].similarity == 1.0

    def test_a_zone_comparable_on_nothing_scores_zero(self):
        blank = ZoneProfile(zone="Blank", projects=5)

        ranked = compare(_profile("Ref"), [blank])

        assert ranked[0].similarity == 0.0
        assert ranked[0].scores == {}

    def test_the_scores_behind_the_ranking_are_returned(self):
        """So a reader can disagree with the weighting rather than trust it."""
        ranked = compare(_profile("Ref"), [_profile("Other")])

        assert set(ranked[0].scores) == {"product_mix", "price", "concentration", "delivery"}
