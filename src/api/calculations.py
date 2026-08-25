"""The arithmetic behind the insight endpoints.

Extracted from the route handlers so each formula can be checked against a
hand-computed answer rather than against whatever the database happens to hold.
Everything here is pure and total: no session, no clock, no exceptions on the
inputs the catalogue actually produces.

Changing any function here changes a published number. tests/test_api/
test_golden_calculations.py holds a digest of each one and fails when the source
moves, so a formula cannot change without someone deciding whether
FORMULA_VERSIONS should move with it.
"""

#: Fixed, ordered price bands in EGP. Ordered because a histogram that reorders
#: between calls is unreadable, and fixed because moving a boundary silently
#: redistributes every bar.
PRICE_BRACKETS: tuple[tuple[str, float | None], ...] = (
    ("under 5M", 5_000_000),
    ("5M–10M", 10_000_000),
    ("10M–20M", 20_000_000),
    ("20M–50M", 50_000_000),
    ("50M+", None),
)


def share_pct(part: int, whole: int) -> float:
    """`part` as a percentage of `whole`, to two decimals.

    An empty whole is 0.0, not a division error and not 100: no projects means
    no share, and 100 would put a full bar on an empty chart.
    """
    if whole <= 0:
        return 0.0
    return round(100 * part / whole, 2)


def bracket_for(price: float | None) -> str | None:
    """Which band a price falls in. None for an unpublished price, which is
    excluded rather than bucketed — a project with no price is not cheap."""
    if price is None:
        return None
    for name, upper in PRICE_BRACKETS:
        if upper is None or price < upper:
            return name
    return PRICE_BRACKETS[-1][0]


def bracket_distribution(counts: dict[str, int]) -> list[tuple[str, int, float]]:
    """(bracket, projects, pct) for every band, in order, including empty ones.

    All five are always returned so a chart keeps the same bars between calls;
    the percentage is of priced projects only, which is the denominator the
    envelope reports.
    """
    total = sum(counts.values())
    return [
        (name, counts.get(name, 0), share_pct(counts.get(name, 0), total))
        for name, _ in PRICE_BRACKETS
    ]


def round_money(value: float | None) -> float | None:
    """Whole EGP. None stays None — a missing price is not zero."""
    return round(value) if value is not None else None


def round_rate(value: float | None) -> float | None:
    """One decimal, for percentages and year counts. None stays None: an
    unpublished installment plan is not a zero-year one."""
    return round(float(value), 1) if value is not None else None
