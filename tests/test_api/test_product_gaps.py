"""Product gaps: what a zone lacks that the market has proven elsewhere.

An empty cell on its own means nothing — most of the zone x type x band grid is
empty because most products only suit some places. These cases are about the
ordering and the threshold, which is where the signal lives.
"""

from api.product_gaps import GAP, PRESENT, Combination, find_gaps


def _combination(ptype="villa", band="10M-20M", zones=10, projects=50):
    return Combination(
        property_type=ptype,
        price_band=band,
        zones_offering=zones,
        projects_market=projects,
    )


def test_a_combination_the_zone_lacks_is_a_gap():
    rows = find_gaps([_combination()], here={})

    assert rows[0].status == GAP
    assert rows[0].projects_here == 0


def test_a_combination_the_zone_offers_is_present():
    rows = find_gaps([_combination()], here={("villa", "10M-20M"): 4})

    assert rows[0].status == PRESENT
    assert rows[0].projects_here == 4


def test_gaps_come_before_what_the_zone_already_has():
    """The question is what is missing; what is present is context."""
    market = [
        _combination(ptype="villa"),
        _combination(ptype="townhouse"),
    ]

    rows = find_gaps(market, here={("villa", "10M-20M"): 3})

    assert [row.property_type for row in rows] == ["townhouse", "villa"]
    assert [row.status for row in rows] == [GAP, PRESENT]


def test_the_most_widely_proven_gap_comes_first():
    """A product twelve zones sell is a sharper question than one sold in five."""
    market = [
        _combination(ptype="niche", zones=5, projects=8),
        _combination(ptype="proven", zones=12, projects=90),
    ]

    rows = find_gaps(market, here={})

    assert [row.property_type for row in rows] == ["proven", "niche"]


def test_ties_on_zone_count_break_on_market_size():
    market = [
        _combination(ptype="smaller", zones=8, projects=10),
        _combination(ptype="bigger", zones=8, projects=90),
    ]

    rows = find_gaps(market, here={})

    assert [row.property_type for row in rows] == ["bigger", "smaller"]


def test_the_same_type_in_different_bands_is_two_combinations():
    """A zone can sell villas at 20M and have nothing at 5M; that is a gap, and
    collapsing on type alone would hide it."""
    market = [
        _combination(ptype="villa", band="5M-10M"),
        _combination(ptype="villa", band="20M-50M"),
    ]

    rows = find_gaps(market, here={("villa", "20M-50M"): 6})

    gaps = [row for row in rows if row.status == GAP]
    assert [(row.property_type, row.price_band) for row in gaps] == [("villa", "5M-10M")]


def test_a_zone_matching_the_whole_market_reports_no_gaps():
    market = [_combination(ptype="villa"), _combination(ptype="townhouse")]
    here = {("villa", "10M-20M"): 1, ("townhouse", "10M-20M"): 2}

    assert all(row.status == PRESENT for row in find_gaps(market, here))


def test_no_established_combinations_yields_nothing():
    """A zone compared against an empty market has no gaps, rather than every
    product being one."""
    assert find_gaps([], here={}) == []
