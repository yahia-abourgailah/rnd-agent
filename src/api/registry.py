"""What every published metric means, in one place.

A number is only as trustworthy as the definition behind it, and definitions
were previously spread across route docstrings, a markdown file and the heads of
whoever wrote them. They drift that way: `INSIGHTS_EQUATIONS.md` claimed only
one endpoint accepted a zone for a day after all seven did.

This is the source. The glossary endpoint serves it, the response envelope reads
its versions, and the dashboard's tooltips come from the same rows — so a
definition changed here changes everywhere it is shown.
"""

from dataclasses import dataclass, field


@dataclass(frozen=True)
class Metric:
    """One published metric, defined well enough to argue with."""

    #: Endpoint slug, matching the path segment under /insights.
    name: str
    title: str
    #: What a reader is actually asking when they open this chart.
    question: str
    numerator: str
    denominator: str
    #: What narrows the set before the arithmetic runs.
    filters: list[str] = field(default_factory=list)
    #: What is left out, and why. The most-read field here — several endpoints
    #: narrow their denominator and the exclusion is the thing that surprises.
    exclusions: list[str] = field(default_factory=list)
    #: What the number cannot tell you, however good the data gets.
    caveats: list[str] = field(default_factory=list)
    #: Bumped when the arithmetic moves, so a changed number can be told apart
    #: from a changed market.
    formula_version: str = ""
    #: {old field name: replacement}, while both are served.
    deprecated_fields: dict[str, str] = field(default_factory=dict)
    owner: str = "R&D"


_DEDUP_FILTER = "Deduplicated by default: a project both sources list counts once"
_SOURCE_FILTER = "Optional source filter (nawy, property_finder)"
_ZONE_FILTER = "Optional zone filter, resolved through the canonical area"

_COMMON = [_DEDUP_FILTER, _SOURCE_FILTER, _ZONE_FILTER]

#: Every metric the API publishes. Keyed by endpoint slug.
REGISTRY: dict[str, Metric] = {
    "listing-share": Metric(
        name="listing-share",
        title="Developer share of listings",
        question="Which developers hold the most projects?",
        numerator="Projects belonging to the developer, in scope",
        denominator="All projects in scope",
        filters=_COMMON,
        exclusions=["Projects with no developer are in the denominator, no row"],
        caveats=[
            "Counts listings, not sales, revenue or units — presence, not size",
            "80 small compounds outrank 5 megaprojects",
        ],
        formula_version="market-share-v1",
        deprecated_fields={"market_share_pct": "listing_share_pct"},
    ),
    "market-share": Metric(
        name="market-share",
        title="Developer share of listings (deprecated path)",
        question="Which developers hold the most projects?",
        numerator="Projects belonging to the developer, in scope",
        denominator="All projects in scope",
        filters=_COMMON,
        exclusions=["Projects with no developer are in the denominator, no row"],
        caveats=["Deprecated alias of /insights/listing-share"],
        formula_version="market-share-v1",
        deprecated_fields={"market_share_pct": "listing_share_pct"},
    ),
    "zones": Metric(
        name="zones",
        title="Zone summary",
        question="What does each zone look like — how busy, contested, expensive?",
        numerator="Projects, distinct developers, launches, and price percentiles per zone",
        denominator="Projects in scope with an area",
        filters=_COMMON,
        exclusions=["Projects filed under no area appear in no zone"],
        caveats=[
            "Prices are entry prices: each project contributes its cheapest unit",
            "hhi measures concentration; the developer count alone cannot",
            "median_price_per_sqm covers Nawy only — it is the sole source publishing areas",
        ],
        formula_version="zones-v1",
        deprecated_fields={
            "min_price": "lowest_entry_price",
            "median_price": "median_entry_price",
            "max_price": "highest_entry_price",
        },
    ),
    "price-distribution": Metric(
        name="price-distribution",
        title="Price band distribution",
        question="How does the market split across price bands?",
        numerator="Projects in each of five fixed EGP bands",
        denominator="Projects in scope with a published price",
        filters=_COMMON,
        exclusions=[
            "Projects with no published price — about 41% of the catalogue",
        ],
        caveats=[
            # From docs/analysis/2026-08-26-price-missingness.md.
            "Leans cheap by 2-3 points: Property Finder prices 90% of its "
            "listings against Nawy's 45% and is ~35% cheaper at the median, so "
            "it is 48% of priced rows but 31% of the catalogue",
            "Coverage varies far more by zone than overall — 19% in El Gouna "
            "against 72% in Ras El Hekma. Check meta.coverage_pct before "
            "reading a zone-filtered chart",
        ],
        formula_version="price-distribution-v1",
        deprecated_fields={"total_projects": "projects_with_price"},
    ),
    "property-mix": Metric(
        name="property-mix",
        title="Property type mix",
        question="What is actually being built?",
        numerator="(project, property type) pairs per type",
        denominator="Not a partition — see caveats",
        filters=_COMMON,
        exclusions=["Projects listing no property type"],
        caveats=[
            "Counts sum to more than the number of projects: a project offering "
            "villas and townhouses is in both. A bar chart, never a pie",
        ],
        formula_version="property-mix-v1",
    ),
    "delivery-pipeline": Metric(
        name="delivery-pipeline",
        title="Delivery pipeline",
        question="When does supply come online?",
        numerator="Projects per delivery year",
        denominator="Projects in scope with a delivery year",
        filters=_COMMON,
        exclusions=["About a third of projects publish no delivery date"],
        caveats=["Years are strings and the range can have gaps"],
        formula_version="delivery-pipeline-v1",
    ),
    "whitespace": Metric(
        name="whitespace",
        title="Zone opportunity score",
        question="Which zones hold value with few competitors?",
        numerator="0.6 x (1 - normalised developer count) + 0.4 x normalised entry price",
        denominator="Zones passing min_projects",
        filters=[*_COMMON, "Zones below min_projects are dropped"],
        exclusions=["Thinly-covered zones, which would score high on noise"],
        caveats=[
            "No demand signal: cannot tell 'nobody has built here' from "
            "'nobody wants to'. Needs absorption data, which needs snapshot history",
            "The score is relative to the zones returned; the competition band is absolute",
            "Read rank_stability — 0 or 1 means the position depends on the weighting",
        ],
        formula_version="whitespace-v1",
        deprecated_fields={"median_price": "median_entry_price"},
    ),
    "payment-terms": Metric(
        name="payment-terms",
        title="Financing benchmark",
        question="Which developers ask least up front?",
        numerator="Mean down payment %, and installment years where published",
        denominator="Projects in scope publishing a down payment",
        filters=[*_COMMON, "Developers below min_projects are suppressed"],
        exclusions=[
            "Projects publishing no terms — the narrowest denominator of the set",
            "Developers with fewer than min_projects priced projects",
        ],
        caveats=[
            "Only Nawy publishes installment years, so 303 of 453 developers "
            "can never reach down_payment_and_installments — missing data, not a worse plan",
            "Never rank across terms_completeness groups",
        ],
        formula_version="payment-terms-v1",
    ),
    "product-gaps": Metric(
        name="product-gaps",
        title="Product gaps",
        question="What does this zone not offer that the market does?",
        numerator="Established (type, band) combinations absent from this zone",
        denominator="Combinations offered in at least min_zones zones",
        filters=[_DEDUP_FILTER, _SOURCE_FILTER, "One zone, required"],
        exclusions=["Projects with no price, which have no band"],
        caveats=[
            "A gap means unserved, not that it would sell — an inland zone with "
            "no chalets is a mismatch, not an opportunity",
        ],
        formula_version="product-gaps-v1",
    ),
    "comparable-zones": Metric(
        name="comparable-zones",
        title="Comparable zones",
        question="What is like this zone, and what is like it but cheaper?",
        numerator="Weighted mean of product mix, price, concentration and delivery similarity",
        denominator="Zones passing min_projects",
        filters=[_DEDUP_FILTER, _SOURCE_FILTER, "One reference zone, required"],
        exclusions=["Zones below min_projects, too thin to characterise"],
        caveats=[
            "Resemblance is not substitutability: two zones can look alike and "
            "serve entirely different buyers",
            "A dimension neither zone supports is dropped, not scored zero",
        ],
        formula_version="comparable-zones-v1",
    ),
}


def formula_versions() -> dict[str, str]:
    """{endpoint: version}, for the response envelope."""
    return {name: metric.formula_version for name, metric in REGISTRY.items()}


def deprecated_fields() -> dict[str, dict[str, str]]:
    """{endpoint: {old field: replacement}}, for the response envelope."""
    return {
        name: dict(metric.deprecated_fields)
        for name, metric in REGISTRY.items()
        if metric.deprecated_fields
    }
