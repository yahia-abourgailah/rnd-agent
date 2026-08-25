"""What a zone does not offer that the rest of the market does.

"Few developers in this zone" is far less actionable than "nobody here sells a
10-20M townhouse, and twelve other zones do". This narrows a whole zone down to
the product level.

A cell being empty is not itself interesting: 84% of the zone x type x band grid
is empty, because most products only make sense in some places. What is
interesting is a combination the market has proven — offered in several zones —
that this zone lacks while being otherwise active.

Pure: the SQL supplies market and local counts, and everything below is
arithmetic that can be checked by hand.
"""

from dataclasses import dataclass

#: How many other zones must offer a combination before its absence is worth
#: reporting. Below this it is one developer's experiment, not a market.
DEFAULT_MIN_ZONES = 5

PRESENT = "present"
GAP = "gap"


@dataclass(frozen=True)
class Combination:
    """One (property type, price band) pair, as the wider market shows it."""

    property_type: str
    price_band: str
    zones_offering: int
    projects_market: int


@dataclass
class GapRow:
    property_type: str
    price_band: str
    #: Projects in the requested zone offering this combination. 0 means a gap.
    projects_here: int
    #: Zones offering it anywhere, including this one.
    zones_offering: int
    projects_market: int
    status: str


def find_gaps(
    market: list[Combination], here: dict[tuple[str, str], int]
) -> list[GapRow]:
    """Compare one zone against the market's established combinations.

    Gaps come first, ordered by how widely the market offers them — the most
    proven absence is the one worth a question. Present combinations follow, so
    a caller can see what the zone does have without a second request.
    """
    rows = [
        GapRow(
            property_type=combination.property_type,
            price_band=combination.price_band,
            projects_here=(local := here.get(
                (combination.property_type, combination.price_band), 0
            )),
            zones_offering=combination.zones_offering,
            projects_market=combination.projects_market,
            status=PRESENT if local else GAP,
        )
        for combination in market
    ]
    rows.sort(
        key=lambda row: (
            row.status != GAP,
            -row.zones_offering,
            -row.projects_market,
            row.property_type,
        )
    )
    return rows
