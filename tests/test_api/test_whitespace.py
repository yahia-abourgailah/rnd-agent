"""Whitespace scoring — the one endpoint that takes a position.

Two things are under test, and both are about a number not moving when it
shouldn't: the competition label must depend only on the zone's own developer
count, and rank_stability must say how much a zone's position owes to the
weighting someone picked rather than to the data.
"""

import pytest

from api.whitespace import (
    LOW_MAX_DEVELOPERS,
    MEDIUM_MAX_DEVELOPERS,
    SENSITIVITY_WEIGHTS,
    ZoneStat,
    classify_competition,
    score_zones,
)


def _zone(name, developers=10, price=10_000_000, projects=20):
    return ZoneStat(
        zone=name,
        city=None,
        projects=projects,
        developers=developers,
        median_entry_price=price,
    )


def test_competition_bands_are_absolute():
    assert classify_competition(1) == "low"
    assert classify_competition(LOW_MAX_DEVELOPERS) == "low"
    assert classify_competition(LOW_MAX_DEVELOPERS + 1) == "medium"
    assert classify_competition(MEDIUM_MAX_DEVELOPERS) == "medium"
    assert classify_competition(MEDIUM_MAX_DEVELOPERS + 1) == "high"


def test_a_crowded_zone_is_not_called_low_just_because_a_rival_is_worse():
    """The bug this replaces: min-max normalisation against an outlier put 41 of
    46 zones in "low", including zones with 47 developers."""
    crowded = _zone("New Cairo", developers=202)
    contested = _zone("Sheikh Zayed", developers=47)

    scored = {z.zone: z.competition for z in score_zones([crowded, contested])}

    assert scored["New Cairo"] == "high"
    assert scored["Sheikh Zayed"] == "high"


def test_the_label_does_not_move_when_the_population_does():
    """Adding a zone changes the normalisation, and must not change any other
    zone's band."""
    quiet = _zone("Ras El Hekma", developers=5)

    alone = score_zones([quiet])[0].competition
    crowded_company = {
        z.zone: z.competition for z in score_zones([quiet, _zone("New Cairo", developers=202)])
    }

    assert alone == crowded_company["Ras El Hekma"] == "low"


def test_the_score_weights_competition_above_price_by_default():
    """0.6 on low competition, 0.4 on price level — whitespace is chiefly about
    open lanes."""
    open_cheap = _zone("Open", developers=1, price=1_000_000)
    crowded_pricey = _zone("Crowded", developers=100, price=100_000_000)

    scored = score_zones([open_cheap, crowded_pricey])

    assert scored[0].zone == "Open"
    assert scored[0].opportunity_score == pytest.approx(0.6)


def test_the_weighting_can_be_moved_and_changes_the_ranking():
    """Exposed so the assumption is inspectable rather than hidden in the code."""
    open_cheap = _zone("Open", developers=1, price=1_000_000)
    crowded_pricey = _zone("Crowded", developers=100, price=100_000_000)

    price_led = score_zones([open_cheap, crowded_pricey], competition_weight=0.2)

    assert price_led[0].zone == "Crowded"


def test_a_zone_topping_every_weighting_is_maximally_stable():
    """Best on both axes, so no weighting can dislodge it — that is a finding."""
    best = _zone("Best", developers=1, price=100_000_000)
    others = [_zone(f"Z{i}", developers=50 + i, price=1_000_000) for i in range(6)]

    scored = {z.zone: z.rank_stability for z in score_zones([best, *others])}

    assert scored["Best"] == len(SENSITIVITY_WEIGHTS)


def test_a_zone_outside_the_top_n_under_every_weighting_scores_zero():
    """The signal that a zone's presence in a list is an artefact."""
    contenders = [_zone(f"Top{i}", developers=1, price=90_000_000 + i) for i in range(5)]
    also_ran = _zone("Also", developers=200, price=1_000_000)

    scored = {z.zone: z.rank_stability for z in score_zones([*contenders, also_ran])}

    assert scored["Also"] == 0


def test_stability_is_bounded_by_the_number_of_weightings():
    scored = score_zones([_zone("Only")])

    assert 0 <= scored[0].rank_stability <= len(SENSITIVITY_WEIGHTS)


def test_a_single_zone_scores_neutrally_rather_than_dividing_by_zero():
    scored = score_zones([_zone("Only")])

    assert scored[0].opportunity_score == pytest.approx(0.5)


def test_no_zones_yields_no_rows():
    assert score_zones([]) == []


def test_a_zone_without_a_price_is_scored_as_the_cheapest_not_dropped():
    """A missing median must not remove the zone from the ranking entirely —
    competition is still a real signal about it."""
    priced = _zone("Priced", developers=1, price=50_000_000)
    unpriced = ZoneStat(
        zone="Unpriced", city=None, projects=20, developers=1, median_entry_price=None
    )

    zones = {z.zone for z in score_zones([priced, unpriced])}

    assert zones == {"Priced", "Unpriced"}


def test_results_are_ordered_by_score():
    scored = score_zones(
        [
            _zone("Mid", developers=20, price=50_000_000),
            _zone("Open", developers=1, price=90_000_000),
            _zone("Crowded", developers=180, price=10_000_000),
        ]
    )

    assert [z.zone for z in scored] == ["Open", "Mid", "Crowded"]
