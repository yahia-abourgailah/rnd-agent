"""Which zones resemble a given zone, and in what respects.

The question managers actually ask is "what is like New Cairo but cheaper", and
a cluster label cannot answer it — it says two zones are alike without saying
how alike, in what way, or which is cheaper. So this ranks zones by similarity
and returns the per-dimension scores behind the ranking, leaving the reader able
to disagree with the weighting.

Four dimensions, each scored 0..1 and combined by a weighted mean over whichever
are comparable. Pure: profiles in, ranking out.
"""

import math
from dataclasses import dataclass, field

#: How much each dimension counts. Product mix leads because two zones selling
#: different things are not comparable however close their prices; price is next
#: because it is the substitution question being asked.
WEIGHTS = {
    "product_mix": 0.35,
    "price": 0.30,
    "concentration": 0.20,
    "delivery": 0.15,
}

#: Beyond this ratio two zones are priced in different markets and score 0.
#: Threefold: a zone at 30M against one at 10M is not an alternative to it.
MAX_PRICE_RATIO = 3.0

#: Years apart at which delivery horizons stop resembling each other at all.
MAX_DELIVERY_GAP_YEARS = 4.0


@dataclass(frozen=True)
class ZoneProfile:
    """One zone reduced to what makes it comparable."""

    zone: str
    projects: int
    median_entry_price: float | None = None
    #: {property type: share of the zone's project-type pairs}, summing to 1.
    product_mix: dict[str, float] = field(default_factory=dict)
    hhi: float | None = None
    median_delivery_year: float | None = None


@dataclass
class Comparison:
    zone: str
    projects: int
    similarity: float
    #: Per dimension, so a reader can see which ones carried the score and
    #: which were not comparable at all.
    scores: dict[str, float]
    median_entry_price: float | None
    #: This zone's median entry price over the reference zone's. Below 1 is
    #: cheaper, which is the half of the question a similarity score alone
    #: cannot answer.
    price_ratio: float | None
    hhi: float | None
    median_delivery_year: float | None


def cosine(a: dict[str, float], b: dict[str, float]) -> float | None:
    """Overlap of two product mixes, 0..1. None when either is empty — no
    products is not "sells different things"."""
    if not a or not b:
        return None
    shared = set(a) & set(b)
    dot = sum(a[key] * b[key] for key in shared)
    norm_a = math.sqrt(sum(value * value for value in a.values()))
    norm_b = math.sqrt(sum(value * value for value in b.values()))
    if not norm_a or not norm_b:
        return None
    return round(dot / (norm_a * norm_b), 3)


def price_similarity(a: float | None, b: float | None) -> float | None:
    """1.0 for identical medians, falling to 0 at MAX_PRICE_RATIO apart.

    Compared as a ratio rather than a difference: 5M against 10M is the same
    gulf as 50M against 100M, and a difference would call the first pair close.
    """
    if not a or not b:
        return None
    ratio = max(a, b) / min(a, b)
    if ratio >= MAX_PRICE_RATIO:
        return 0.0
    return round(1 - (ratio - 1) / (MAX_PRICE_RATIO - 1), 3)


def concentration_similarity(a: float | None, b: float | None) -> float | None:
    """Both already 0..1, so the gap between them is the score's complement."""
    if a is None or b is None:
        return None
    return round(1 - abs(a - b), 3)


def delivery_similarity(a: float | None, b: float | None) -> float | None:
    """How close two zones' median delivery horizons are."""
    if a is None or b is None:
        return None
    gap = abs(a - b)
    if gap >= MAX_DELIVERY_GAP_YEARS:
        return 0.0
    return round(1 - gap / MAX_DELIVERY_GAP_YEARS, 3)


def _combine(scores: dict[str, float]) -> float:
    """Weighted mean over the dimensions that were comparable.

    Renormalised rather than treating an absent dimension as zero: a zone whose
    delivery dates are unpublished is not maximally dissimilar on delivery, it
    is simply not comparable there.
    """
    usable = {name: value for name, value in scores.items() if value is not None}
    if not usable:
        return 0.0
    total_weight = sum(WEIGHTS[name] for name in usable)
    return round(
        sum(WEIGHTS[name] * value for name, value in usable.items()) / total_weight, 3
    )


def compare(reference: ZoneProfile, others: list[ZoneProfile]) -> list[Comparison]:
    """Rank `others` by how much they resemble `reference`, closest first."""
    results = []
    for other in others:
        if other.zone == reference.zone:
            continue
        scores = {
            "product_mix": cosine(reference.product_mix, other.product_mix),
            "price": price_similarity(
                reference.median_entry_price, other.median_entry_price
            ),
            "concentration": concentration_similarity(reference.hhi, other.hhi),
            "delivery": delivery_similarity(
                reference.median_delivery_year, other.median_delivery_year
            ),
        }
        ratio = (
            round(other.median_entry_price / reference.median_entry_price, 2)
            if other.median_entry_price and reference.median_entry_price
            else None
        )
        results.append(
            Comparison(
                zone=other.zone,
                projects=other.projects,
                similarity=_combine(scores),
                scores={k: v for k, v in scores.items() if v is not None},
                median_entry_price=other.median_entry_price,
                price_ratio=ratio,
                hhi=other.hhi,
                median_delivery_year=other.median_delivery_year,
            )
        )
    results.sort(key=lambda row: (-row.similarity, row.zone))
    return results
