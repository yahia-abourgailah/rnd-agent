"""Scoring zones by opportunity: high prices, few competitors.

The only endpoint that takes a position rather than reporting a fact, so its two
judgement calls are made explicit here — where the competition bands sit, and
how much the weighting matters.

Pure: no session. The arithmetic is checkable against hand-computed fixtures,
which is the point of separating it from the route.
"""

from dataclasses import dataclass

#: Developers per zone, as absolute counts rather than a share of the observed
#: range. Taken from the terciles of the full zone distribution (p33 = 8,
#: p66 = 16 across 46 zones) and fixed here so a label means the same thing in
#: every response.
#:
#: Relative bands could not work: the distribution is skewed by one outlier —
#: New Cairo at 202 developers against a median of 10 — which compressed 41 of
#: 46 zones into "low", including zones with 47 competitors.
LOW_MAX_DEVELOPERS = 8
MEDIUM_MAX_DEVELOPERS = 16

#: Weightings the ranking is re-run under, to report how much a zone's position
#: depends on the 0.6/0.4 split someone picked. Each is the weight on low
#: competition; the remainder goes to price level.
SENSITIVITY_WEIGHTS = (0.4, 0.5, 0.6, 0.7)

#: A zone is "stable" if it holds a top-N place across weightings.
STABILITY_TOP_N = 5

DEFAULT_COMPETITION_WEIGHT = 0.6


@dataclass(frozen=True)
class ZoneStat:
    """One zone's raw figures, before any judgement is applied."""

    zone: str
    city: str | None
    projects: int
    developers: int
    median_entry_price: float | None


@dataclass
class ScoredZone:
    zone: str
    city: str | None
    projects: int
    developers: int
    median_entry_price: float | None
    opportunity_score: float
    competition: str
    #: How many of SENSITIVITY_WEIGHTS keep this zone in the top N. 0 means its
    #: position is an artefact of the weighting; len(SENSITIVITY_WEIGHTS) means
    #: it survives every reasonable choice.
    rank_stability: int


def classify_competition(developers: int) -> str:
    """Absolute band. Unchanged by `limit`, `min_projects` or `source` — only by
    the zone's own developer count."""
    if developers <= LOW_MAX_DEVELOPERS:
        return "low"
    if developers <= MEDIUM_MAX_DEVELOPERS:
        return "medium"
    return "high"


def _norm(value: float, low: float, high: float) -> float:
    """Min-max into 0..1; 0.5 when the range is flat, so a single-zone result
    scores neutrally rather than dividing by zero."""
    return (value - low) / (high - low) if high > low else 0.5


def _score(crowd: float, value: float, competition_weight: float) -> float:
    return competition_weight * (1 - crowd) + (1 - competition_weight) * value


def _rank_stability(scores_by_weight: dict[float, list[str]]) -> dict[str, int]:
    """How many weightings keep each zone in the top N."""
    counts: dict[str, int] = {}
    for ranked in scores_by_weight.values():
        for zone in ranked[:STABILITY_TOP_N]:
            counts[zone] = counts.get(zone, 0) + 1
    return counts


def score_zones(
    stats: list[ZoneStat], competition_weight: float = DEFAULT_COMPETITION_WEIGHT
) -> list[ScoredZone]:
    """Rank zones, and report how much that ranking depends on the weighting.

    `stats` must be every zone passing the project threshold, not a page of
    them: the normalisation runs across the population, so a truncated input
    would rescore the zones it does contain.
    """
    if not stats:
        return []

    dev_lo, dev_hi = min(s.developers for s in stats), max(s.developers for s in stats)
    prices = [float(s.median_entry_price or 0) for s in stats]
    price_lo, price_hi = min(prices), max(prices)

    crowd = {s.zone: _norm(s.developers, dev_lo, dev_hi) for s in stats}
    value = {
        s.zone: _norm(float(s.median_entry_price or 0), price_lo, price_hi) for s in stats
    }

    ranked_by_weight = {
        weight: [
            s.zone
            for s in sorted(
                stats,
                key=lambda s: _score(crowd[s.zone], value[s.zone], weight),
                reverse=True,
            )
        ]
        for weight in SENSITIVITY_WEIGHTS
    }
    stability = _rank_stability(ranked_by_weight)

    scored = [
        ScoredZone(
            zone=s.zone,
            city=s.city,
            projects=s.projects,
            developers=s.developers,
            median_entry_price=s.median_entry_price,
            opportunity_score=round(
                _score(crowd[s.zone], value[s.zone], competition_weight), 2
            ),
            competition=classify_competition(s.developers),
            rank_stability=stability.get(s.zone, 0),
        )
        for s in stats
    ]
    scored.sort(key=lambda z: z.opportunity_score, reverse=True)
    return scored
