"""Request/response models for the read/insights API (the shapes the CRM consumes)."""

import uuid
from datetime import datetime
from typing import Annotated

from pydantic import BaseModel, Field, StringConstraints


class MetaOut(BaseModel):
    """Scope, coverage and age, on every insights response.

    Read `coverage_pct` before comparing two charts: several endpoints narrow
    the denominator differently, and `exclusion_reasons` says how.
    """

    universe: str
    dedup: bool
    source: str | None = None
    zone: str | None = None
    scoped_projects: int
    included: int
    excluded: int
    coverage_pct: float
    exclusion_reasons: dict[str, int] = Field(default_factory=dict)
    captured_at: datetime | None = None
    #: None when nothing has ever been collected — not the same as zero.
    data_age_days: int | None = None
    #: fresh (<=7d) | aging (<=21d) | stale | unknown (no snapshots yet)
    freshness: str
    #: Changes when the arithmetic changes, so a moved number can be told apart
    #: from a moved market.
    formula_version: str
    #: {old field: replacement}. Both are populated for one release; migrate
    #: to the replacement and the old name goes away.
    deprecated_fields: dict[str, str] = Field(default_factory=dict)


class MarketShareRow(BaseModel):
    """A developer's share of listings — not of sales, revenue or units."""

    developer_id: str
    developer: str
    projects: int
    #: Share of listings in scope. Counts presence, not market size.
    listing_share_pct: float
    #: Deprecated alias for listing_share_pct.
    market_share_pct: float


class MarketShareResponse(BaseModel):
    meta: MetaOut
    source: str | None
    zone: str | None
    total_projects: int
    developer_count: int
    results: list[MarketShareRow]


class ZoneRow(BaseModel):
    """Entry prices: each project contributes its cheapest listed unit, so
    these describe where a zone starts, not what a home there costs."""

    zone: str
    city: str | None
    projects: int
    developers: int
    launches: int
    lowest_entry_price: float | None
    median_entry_price: float | None
    highest_entry_price: float | None
    #: Deprecated aliases for the three above.
    min_price: float | None
    median_price: float | None
    max_price: float | None
    #: Herfindahl-Hirschman index, 0..1. How concentrated the zone is among its
    #: developers, which `developers` alone cannot show: 40 developers with one
    #: holding 60% is not a competitive zone.
    hhi: float | None = None
    #: fragmented (<0.15) | moderate (<0.25) | concentrated. Null when the zone
    #: has no projects with a developer.
    concentration: str | None = None
    #: Median EGP per square metre — the only price comparable across unit
    #: sizes. Median rather than a range: about 1% of unit areas are bad enough
    #: to put the extremes between 1 and 1,500,000 per sqm.
    median_price_per_sqm: float | None = None
    #: Units behind that median. Only Nawy publishes areas, so this is far
    #: smaller than `projects` and is null for a Property-Finder-only zone.
    units_measured: int = 0


class ZonesResponse(BaseModel):
    meta: MetaOut
    source: str | None
    results: list[ZoneRow]


class PriceBracketRow(BaseModel):
    bracket: str
    projects: int
    pct: float


class PriceDistributionResponse(BaseModel):
    meta: MetaOut
    source: str | None
    #: Projects with a published price — the denominator of every pct below,
    #: and well short of the catalogue.
    projects_with_price: int
    #: Deprecated alias for projects_with_price.
    total_projects: int
    results: list[PriceBracketRow]


class PropertyTypeRow(BaseModel):
    property_type: str
    projects: int


class PropertyMixResponse(BaseModel):
    meta: MetaOut
    source: str | None
    results: list[PropertyTypeRow]


class DeliveryYearRow(BaseModel):
    year: str
    projects: int


class DeliveryPipelineResponse(BaseModel):
    meta: MetaOut
    source: str | None
    results: list[DeliveryYearRow]


class WhitespaceRow(BaseModel):
    zone: str
    city: str | None
    projects: int
    developers: int
    median_entry_price: float | None
    #: Deprecated alias for median_entry_price.
    median_price: float | None
    #: Absolute developer-count band, so it does not move with limit, source
    #: or min_projects: low <= 8, medium <= 16, high above.
    competition: str
    opportunity_score: float  # 0..1 — higher = more value, less competition
    #: Of 4 weightings tried, how many keep this zone in the top 5. 0-1 means
    #: its position depends on the weighting someone picked, not on the data.
    rank_stability: int


class WhitespaceResponse(BaseModel):
    meta: MetaOut
    source: str | None
    note: str
    results: list[WhitespaceRow]


class ProductGapRow(BaseModel):
    """One (property type, price band) pair, compared against the market."""

    property_type: str
    price_band: str
    #: Projects in this zone offering it. 0 is what makes it a gap.
    projects_here: int
    #: Zones offering it anywhere, including this one. The higher this is, the
    #: more established the product and the sharper the question its absence
    #: raises.
    zones_offering: int
    projects_market: int
    #: gap | present
    status: str


class ProductGapsResponse(BaseModel):
    meta: MetaOut
    zone: str
    source: str | None
    #: Projects in the zone. A gap in a zone with four projects means much less
    #: than one in a zone with four hundred.
    projects_in_zone: int
    #: Combinations offered in at least `min_zones` zones — what "the market
    #: has proven" means for this response.
    established_combinations: int
    gaps: int
    note: str
    #: Gaps first, most widely proven first; present combinations after, as
    #: context.
    results: list[ProductGapRow]


class ComparableZoneRow(BaseModel):
    """One zone measured against the reference zone."""

    zone: str
    projects: int
    #: 0..1, a weighted mean over the dimensions that were comparable.
    similarity: float
    #: The per-dimension scores behind it. A dimension is absent when the two
    #: zones could not be compared on it — not scored zero.
    scores: dict[str, float]
    median_entry_price: float | None
    #: This zone's median entry price over the reference zone's. Below 1 is
    #: cheaper — the half of "like X but cheaper" a similarity cannot answer.
    price_ratio: float | None
    hhi: float | None
    median_delivery_year: float | None


class ComparableZonesResponse(BaseModel):
    meta: MetaOut
    zone: str
    source: str | None
    reference_median_entry_price: float | None
    note: str
    results: list[ComparableZoneRow]


class MetricDefinition(BaseModel):
    """What one published metric means. Served so tooltips and this API cannot
    drift apart — both read the same rows."""

    name: str
    title: str
    question: str
    numerator: str
    denominator: str
    filters: list[str]
    #: What is left out, and why. Usually the surprising part.
    exclusions: list[str]
    #: What the number cannot tell you however good the data gets.
    caveats: list[str]
    formula_version: str
    deprecated_fields: dict[str, str]
    owner: str


class GlossaryResponse(BaseModel):
    note: str
    metrics: list[MetricDefinition]


class PaymentTermsRow(BaseModel):
    """One developer's published financing, with the sample it averages."""

    developer: str
    #: Projects behind the averages. An average without its sample size is
    #: not a benchmark.
    projects: int
    avg_down_payment_pct: float | None
    #: None means the source does not publish installment years — only Nawy
    #: does. Rendering it as 0 turns absent information into a claim.
    avg_installment_years: float | None
    #: down_payment_and_installments | down_payment_only. Do not compare
    #: across the two: one is a full plan, the other a fragment of one.
    terms_completeness: str


class PaymentTermsResponse(BaseModel):
    meta: MetaOut
    source: str | None
    market_avg_down_payment_pct: float | None
    market_avg_installment_years: float | None
    #: {terms_completeness: developers}, before `limit` truncates the list —
    #: so a caller can see how much of the market each group represents.
    segments: dict[str, int] = Field(default_factory=dict)
    note: str
    #: Grouped by completeness, easiest-first within each group. The order is
    #: not a ranking across groups.
    results: list[PaymentTermsRow]


class DuplicateStat(BaseModel):
    total: int
    unique: int
    duplicates: int
    duplicate_rate_pct: float


class SourceCoverageRow(BaseModel):
    source: str
    projects: int
    shared_with_other_source: int
    unique_to_source: int


class CompletenessStat(BaseModel):
    projects: int
    with_price_pct: float
    with_developer_pct: float
    with_area_pct: float
    with_delivery_date_pct: float


class SourceOverlapRow(BaseModel):
    """How much of a source's catalogue another source also reports. Both sides
    of a duplicate pair count, so the source that wins canonical does not look
    as though it contributes everything alone."""

    source: str
    projects: int
    shared: int
    unique: int


class QualityResponse(BaseModel):
    developers: DuplicateStat
    projects: DuplicateStat
    source_coverage: list[SourceCoverageRow]
    source_overlap: list[SourceOverlapRow]
    completeness: CompletenessStat
    note: str


class ChatRequest(BaseModel):
    message: Annotated[
        str,
        StringConstraints(strip_whitespace=True, min_length=1, max_length=2000),
    ]
    #: A UUID the server issued, not a name of your choosing. Omit to start a
    #: conversation; echo the returned value back to continue one.
    #:
    #: Typed as a UUID so an id cannot be guessed or enumerated — thread ids like
    #: "hdhdhd" reached production before this. Note what it does NOT do: with a
    #: single shared API key every caller is the same principal, so this prevents
    #: guessing, not cross-user access. Per-user isolation needs per-user auth.
    conversation_id: uuid.UUID | None = Field(
        default=None,
        description="A conversation id previously returned by this endpoint.",
    )


class ChatResponse(BaseModel):
    reply: str
    conversation_id: str


class LaunchEventRow(BaseModel):
    """One thing that changed. `kind` decides which optional fields are set."""

    kind: str
    project_id: str
    name: str
    developer: str | None
    zone: str | None
    source: str
    occurred_at: datetime
    min_price: float | None = None
    from_price: float | None = None
    to_price: float | None = None
    change_pct: float | None = None


class LaunchesResponse(BaseModel):
    since: datetime
    min_change_pct: float
    #: How many collection runs the window covers. Price movement needs at
    #: least two, so this tells a caller whether an empty feed means "nothing
    #: moved" or "not enough history yet".
    snapshot_runs_in_window: int
    total: int
    results: list[LaunchEventRow]


class ProjectRow(BaseModel):
    project_id: str
    name: str
    developer: str | None
    zone: str | None
    source: str
    min_price: float | None
    currency: str | None
    property_types: list[str]
    is_launch: bool
    delivery_date: str | None
    first_seen_at: datetime


class ProjectsResponse(BaseModel):
    total: int
    limit: int
    offset: int
    results: list[ProjectRow]


class UnitSummaryOut(BaseModel):
    count: int
    min_price: float | None
    max_price: float | None
    price_per_sqm_min: float | None
    price_per_sqm_max: float | None
    bedrooms: dict[int, int]
    property_types: dict[str, int]
    finishing: dict[str, int]


class PriceSnapshot(BaseModel):
    snapshot_at: datetime
    min_price: float | None
    max_price: float | None
    total_units: int | None


class ProjectDetail(BaseModel):
    project: ProjectRow
    #: Set when the requested id was a duplicate; the project above is the
    #: canonical row it resolves to, so a link built from any source lands
    #: somewhere useful instead of 404ing.
    requested_id: str | None = None
    #: Which sources contribute unit rows. Empty means no source does, which is
    #: different from a project having no units.
    units_available_from: list[str]
    units: UnitSummaryOut
    price_history: list[PriceSnapshot]
    #: Facilities, gathered across every source reporting this project.
    #: Property Finder is the only source publishing them today, so this is
    #: empty for a project only Nawy lists — missing data, not no facilities.
    amenities: list[str]
    also_listed_on: list[str]
