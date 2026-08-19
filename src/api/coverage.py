"""The envelope every insights response carries: what it counted, what it left
out, and how old the underlying data is.

Three of these endpoints quietly narrow their denominator — price-distribution
to projects with a price, delivery-pipeline to those with a date, payment-terms
to those publishing terms. Each is correct alone; side by side on a dashboard
they imply a consistency that is not there. Stating the denominator in the
response is what stops a 59% subset being read as the whole market.

Pure: no session, no clock of its own. `now` is passed in so freshness is
testable rather than dependent on when the suite runs.
"""

from dataclasses import dataclass, field
from datetime import datetime

#: What a caller is looking at when no source filter is applied. Stated in the
#: response because "the market" means these two sources and nothing else.
UNIVERSE = "projects listed on Nawy or Property Finder"

#: Upper bounds in days. Collection runs every 6-12 hours, so a week without a
#: snapshot already means something is wrong, and three weeks means the figures
#: describe a market that has moved on.
FRESH_MAX_DAYS = 7
AGING_MAX_DAYS = 21

FRESH = "fresh"
AGING = "aging"
STALE = "stale"
#: No snapshot at all — distinct from old, and a different problem.
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Meta:
    """Scope, coverage and age for one response."""

    universe: str
    dedup: bool
    scoped_projects: int
    included: int
    excluded: int
    coverage_pct: float
    exclusion_reasons: dict[str, int] = field(default_factory=dict)
    captured_at: datetime | None = None
    data_age_days: int | None = None
    freshness: str = UNKNOWN
    formula_version: str = ""
    #: {old field name: its replacement}, for the release both are served.
    deprecated_fields: dict[str, str] = field(default_factory=dict)
    source: str | None = None
    zone: str | None = None


def data_age_days(captured_at: datetime | None, now: datetime) -> int | None:
    """Whole days since the most recent snapshot. None when nothing was ever
    captured, which is not the same as zero days old."""
    if captured_at is None:
        return None
    return max(0, (now - captured_at).days)


def classify_freshness(age_days: int | None) -> str:
    """Age band. Absent history reports `unknown` rather than `stale`: nothing
    has gone off, nothing has been collected."""
    if age_days is None:
        return UNKNOWN
    if age_days <= FRESH_MAX_DAYS:
        return FRESH
    if age_days <= AGING_MAX_DAYS:
        return AGING
    return STALE


def coverage_pct(included: int, scoped: int) -> float:
    """Share of the scoped set this answer actually counted.

    An empty scope reports 0.0, not 100: counting none of nothing is not full
    coverage, and a chart claiming 100% over no rows misleads worse than a zero.
    """
    if scoped <= 0:
        return 0.0
    return round(100 * included / scoped, 1)


def build_meta(
    *,
    scoped: int,
    included: int,
    reasons: dict[str, int] | None = None,
    captured_at: datetime | None,
    now: datetime,
    formula_version: str,
    deprecated_fields: dict[str, str] | None = None,
    dedup: bool,
    source: str | None = None,
    zone: str | None = None,
) -> Meta:
    """Assemble the envelope. `included` is what the endpoint counted; the
    exclusion reasons explain the gap to `scoped`."""
    age = data_age_days(captured_at, now)
    return Meta(
        universe=UNIVERSE if source is None else f"projects listed on {source}",
        dedup=dedup,
        scoped_projects=scoped,
        included=included,
        excluded=max(0, scoped - included),
        coverage_pct=coverage_pct(included, scoped),
        exclusion_reasons={k: v for k, v in (reasons or {}).items() if v},
        captured_at=captured_at,
        data_age_days=age,
        freshness=classify_freshness(age),
        formula_version=formula_version,
        deprecated_fields=deprecated_fields or {},
        source=source,
        zone=zone,
    )
