"""Insights endpoints — aggregate views over the relational catalogue for the
CRM dashboard and ad-hoc R&D analysis. Read-only."""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import Float, case, cast, func, select
from sqlalchemy.orm import Session

from api.dependencies import get_session
from api.envelope import meta_for
from api.queries import canonical_area_city, canonical_area_name, join_areas, scoped as _scoped
from api.schemas import (
    DeliveryPipelineResponse,
    DeliveryYearRow,
    MarketShareResponse,
    MarketShareRow,
    MetaOut,
    PaymentTermsResponse,
    PaymentTermsRow,
    PriceBracketRow,
    PriceDistributionResponse,
    PropertyMixResponse,
    PropertyTypeRow,
    WhitespaceResponse,
    WhitespaceRow,
    ZoneRow,
    ZonesResponse,
)
from api.whitespace import DEFAULT_COMPETITION_WEIGHT, ZoneStat, score_zones
from db.tables import Developer, Project


def _round(value: float | None) -> float | None:
    return round(value) if value is not None else None


def _meta(
    session,
    endpoint,
    source,
    dedup,
    *,
    zone=None,
    included_where=None,
    included=None,
    reason=None,
):
    """The response envelope, as the schema wants it."""
    return MetaOut(
        **meta_for(
            session,
            endpoint=endpoint,
            source=source,
            zone=zone,
            dedup=dedup,
            included_where=included_where,
            included=included,
            reason=reason,
        ).__dict__
    )


router = APIRouter(prefix="/insights", tags=["insights"])


@router.get("/listing-share", response_model=MarketShareResponse)
@router.get("/market-share", response_model=MarketShareResponse, deprecated=True)
def listing_share(
    source: str | None = Query(None, description="Filter by source name, e.g. 'nawy'"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    limit: int = Query(15, ge=1, le=100),
    session: Session = Depends(get_session),
) -> MarketShareResponse:
    """Developer share of listings, by number of projects.

    Named for what it measures. "Market share" implied a share of sales or
    revenue; this counts how many projects a developer has listed, so a company
    with 80 small compounds outranks one with 5 megaprojects. Served at
    /market-share as well until that name is retired.

    With dedup=True (default) the same real developer/project seen by both
    sources is counted once — projects were repointed to the canonical developer
    and duplicate projects are excluded. Set dedup=False for raw per-source rows.
    """
    per_dev = _scoped(
        select(Developer.id, Developer.name, func.count(Project.id).label("projects"))
        .join(Project, Project.developer_id == Developer.id)
        .group_by(Developer.id, Developer.name)
        .order_by(func.count(Project.id).desc()),
        source,
        zone,
        dedup,
    ).limit(limit)

    total = session.scalar(_scoped(select(func.count(Project.id)), source, zone, dedup)) or 0
    dev_count = (
        session.scalar(
            _scoped(select(func.count(func.distinct(Project.developer_id))), source, zone, dedup)
        )
        or 0
    )

    results = [
        MarketShareRow(
            developer_id=str(dev_id),
            developer=name,
            projects=n,
            listing_share_pct=round(100 * n / total, 2) if total else 0.0,
            market_share_pct=round(100 * n / total, 2) if total else 0.0,
        )
        for dev_id, name, n in session.execute(per_dev).all()
    ]
    return MarketShareResponse(
        meta=_meta(
            session,
            "market-share",
            source,
            dedup,
            zone=zone,
            # A project with no developer cannot be attributed to one, so it is
            # in the denominator of every share while appearing in no row.
            included_where=Project.developer_id.isnot(None),
            reason="no developer on the project",
        ),
        source=source,
        zone=zone,
        total_projects=total,
        developer_count=dev_count,
        results=results,
    )


@router.get("/zones", response_model=ZonesResponse)
def zones(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> ZonesResponse:
    """Per-zone summary: activity (projects), competition (distinct developers),
    launches, and the price range. Reveals hotspots vs. open zones at a glance."""
    median = func.percentile_cont(0.5).within_group(Project.min_price.asc())
    stmt = _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                canonical_area_city().label("city"),
                func.count(Project.id).label("projects"),
                func.count(func.distinct(Project.developer_id)).label("developers"),
                func.count(Project.id)
                .filter(Project.is_launch.is_(True))
                .label("launches"),
                func.min(Project.min_price),
                median,
                func.max(Project.min_price),
            ).select_from(Project)
        )
        .group_by(canonical_area_name(), canonical_area_city())
        .order_by(func.count(Project.id).desc()),
        source,
        zone,
        dedup,
        areas_joined=True,
    ).limit(limit)

    results = [
        ZoneRow(
            zone=name,
            city=city,
            projects=projects,
            developers=developers,
            launches=launches,
            lowest_entry_price=_round(minp),
            median_entry_price=_round(med),
            highest_entry_price=_round(maxp),
            min_price=_round(minp),
            median_price=_round(med),
            max_price=_round(maxp),
        )
        for name, city, projects, developers, launches, minp, med, maxp in (
            session.execute(stmt).all()
        )
    ]
    return ZonesResponse(
        meta=_meta(
            session,
            "zones",
            source,
            dedup,
            zone=zone,
            # The area join is inner, so a project filed under no area is in no
            # zone row at all.
            included_where=Project.area_id.isnot(None),
            reason="no area on the project",
        ),
        source=source,
        results=results,
    )


_PRICE_BRACKETS = ["under 5M", "5M–10M", "10M–20M", "20M–50M", "50M+"]


@router.get("/price-distribution", response_model=PriceDistributionResponse)
def price_distribution(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    session: Session = Depends(get_session),
) -> PriceDistributionResponse:
    """How the market splits across price brackets (starting price, EGP)."""
    bracket = case(
        (Project.min_price < 5_000_000, "under 5M"),
        (Project.min_price < 10_000_000, "5M–10M"),
        (Project.min_price < 20_000_000, "10M–20M"),
        (Project.min_price < 50_000_000, "20M–50M"),
        else_="50M+",
    ).label("bracket")
    stmt = _scoped(
        select(bracket, func.count(Project.id))
        .where(Project.min_price.isnot(None))
        .group_by(bracket),
        source,
        zone,
        dedup,
    )
    counts = dict(session.execute(stmt).all())
    total = sum(counts.values())
    results = [
        PriceBracketRow(
            bracket=b,
            projects=counts.get(b, 0),
            pct=round(100 * counts.get(b, 0) / total, 2) if total else 0.0,
        )
        for b in _PRICE_BRACKETS
    ]
    return PriceDistributionResponse(
        meta=_meta(
            session,
            "price-distribution",
            source,
            dedup,
            zone=zone,
            included_where=Project.min_price.isnot(None),
            reason="no published price",
        ),
        source=source,
        projects_with_price=total,
        total_projects=total,
        results=results,
    )


@router.get("/property-mix", response_model=PropertyMixResponse)
def property_mix(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    session: Session = Depends(get_session),
) -> PropertyMixResponse:
    """Project counts by property type (a project can offer several)."""
    base = _scoped(select(func.unnest(Project.property_types).label("ptype")), source, zone, dedup)
    sub = base.subquery()
    stmt = (
        select(sub.c.ptype, func.count().label("n"))
        .group_by(sub.c.ptype)
        .order_by(func.count().desc())
    )
    results = [
        PropertyTypeRow(property_type=ptype, projects=n)
        for ptype, n in session.execute(stmt).all()
        if ptype
    ]
    return PropertyMixResponse(
        meta=_meta(
            session,
            "property-mix",
            source,
            dedup,
            zone=zone,
            # Counted in projects, not in (project, type) pairs: the row counts
            # below deliberately sum to more than this, and mixing the two units
            # in one envelope would make coverage read above 100%.
            included_where=func.cardinality(Project.property_types) > 0,
            reason="no property types listed",
        ),
        source=source,
        results=results,
    )


@router.get("/delivery-pipeline", response_model=DeliveryPipelineResponse)
def delivery_pipeline(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    session: Session = Depends(get_session),
) -> DeliveryPipelineResponse:
    """Projects by delivery year — the supply pipeline coming online."""
    year = func.substr(Project.delivery_date, 1, 4).label("year")
    stmt = _scoped(
        select(year, func.count(Project.id))
        .where(Project.delivery_date.op("~")(r"^[0-9]{4}"))
        .group_by(year)
        .order_by(year),
        source,
        zone,
        dedup,
    )
    results = [DeliveryYearRow(year=y, projects=n) for y, n in session.execute(stmt).all()]
    return DeliveryPipelineResponse(
        meta=_meta(
            session,
            "delivery-pipeline",
            source,
            dedup,
            zone=zone,
            # Only nulls are excluded: a CHECK constraint already guarantees any
            # non-null delivery_date is exactly a four-digit year.
            included_where=Project.delivery_date.isnot(None),
            reason="no delivery date",
        ),
        source=source,
        results=results,
    )


@router.get("/whitespace", response_model=WhitespaceResponse)
def whitespace(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    min_projects: int = Query(5, ge=1, description="Ignore thinly-covered zones"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    competition_weight: float = Query(
        DEFAULT_COMPETITION_WEIGHT,
        ge=0,
        le=1,
        description="Weight on low competition; the remainder goes to price level.",
    ),
    limit: int = Query(15, ge=1, le=100),
    session: Session = Depends(get_session),
) -> WhitespaceResponse:
    """Rank zones by opportunity: high value (entry price) + low competition
    (few developers).

    A directional proxy — true whitespace also needs a demand signal
    (absorption velocity), which arrives once snapshot history exists. Read
    rank_stability before acting on a position: it says how many of four
    weightings keep the zone in the top five."""
    median = func.percentile_cont(0.5).within_group(Project.min_price.asc())
    stmt = _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                canonical_area_city().label("city"),
                func.count(Project.id).label("projects"),
                func.count(func.distinct(Project.developer_id)).label("developers"),
                median.label("median_price"),
            ).select_from(Project)
        )
        .group_by(canonical_area_name(), canonical_area_city())
        .having(func.count(Project.id) >= min_projects),
        source,
        zone,
        dedup,
        areas_joined=True,
    )
    rows = session.execute(stmt).all()
    scored_projects = sum(row.projects for row in rows)
    whitespace_meta = _meta(
        session,
        "whitespace",
        source,
        dedup,
        zone=zone,
        included=scored_projects,
        reason=f"zone has fewer than {min_projects} projects, or no area",
    )
    if not rows:
        return WhitespaceResponse(
            meta=whitespace_meta,
            source=source,
            note="No zones met the threshold.",
            results=[],
        )

    ranked = score_zones(
        [
            ZoneStat(
                zone=name,
                city=city,
                projects=projects,
                developers=developers,
                median_entry_price=median_price,
            )
            for name, city, projects, developers, median_price in rows
        ],
        competition_weight=competition_weight,
    )
    scored = [
        WhitespaceRow(
            zone=z.zone,
            city=z.city,
            projects=z.projects,
            developers=z.developers,
            median_entry_price=_round(z.median_entry_price),
            median_price=_round(z.median_entry_price),
            competition=z.competition,
            opportunity_score=z.opportunity_score,
            rank_stability=z.rank_stability,
        )
        for z in ranked
    ]

    return WhitespaceResponse(
        meta=whitespace_meta,
        source=source,
        note=(
            f"opportunity_score blends low competition ({competition_weight:.0%}) "
            f"+ price level ({1 - competition_weight:.0%}). competition bands are "
            "absolute developer counts, not relative to this result. "
            "rank_stability is out of 4 weightings; 1 or 0 means the position is "
            "an artefact of the weighting, not a finding."
        ),
        results=scored[:limit],
    )


#: How complete a developer's published terms are. Only Nawy publishes
#: installment years, so a Property-Finder-only developer can never reach
#: FULL_TERMS — that is missing data, not a worse plan.
FULL_TERMS = "down_payment_and_installments"
DOWN_PAYMENT_ONLY = "down_payment_only"


# Down-payment % lives in different places per source: Nawy nests it under
# developerPlan, Property Finder puts it at the top level. Coalesce both.
def _down_payment():
    return func.coalesce(
        cast(Project.raw["developerPlan"]["downPaymentPercentage"].astext, Float),
        cast(Project.raw["downPaymentPercentage"].astext, Float),
    )


def _installment_years():
    # Only Nawy exposes installment years on the listing.
    return cast(Project.raw["developerPlan"]["numberOfInstallmentYears"].astext, Float)


@router.get("/payment-terms", response_model=PaymentTermsResponse)
def payment_terms(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    min_projects: int = Query(3, ge=1, description="Ignore developers with few priced projects"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    completeness: str | None = Query(
        None,
        pattern=f"^({FULL_TERMS}|{DOWN_PAYMENT_ONLY})$",
        description="Restrict to one terms group. Omit for both.",
    ),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> PaymentTermsResponse:
    """Financing benchmark per developer — average down payment and, where the
    source publishes it, installment years.

    Grouped by how complete a developer's terms are, and ordered easiest-first
    *within* each group. Only Nawy publishes installment years, so a developer
    seen only on Property Finder can never have them; ranking the two together
    would compare a full plan against a partial one and call the partial one
    better.
    """
    down_payment = _down_payment()
    years = _installment_years()

    stmt = _scoped(
        select(
            Developer.name,
            func.count(Project.id).label("projects"),
            func.avg(down_payment).label("avg_dp"),
            func.avg(years).label("avg_yrs"),
            func.count(years).label("with_years"),
        )
        .join(Project, Project.developer_id == Developer.id)
        .where(down_payment.isnot(None))
        .group_by(Developer.id, Developer.name)
        # Suppressed, not quietly averaged: a mean over one project is not a
        # benchmark, and the row would read as one.
        .having(func.count(Project.id) >= min_projects)
        .order_by(func.avg(down_payment).asc()),
        source,
        zone,
        dedup,
    )

    rows = [
        PaymentTermsRow(
            developer=name,
            projects=projects,
            avg_down_payment_pct=round(float(dp), 1) if dp is not None else None,
            avg_installment_years=round(float(yr), 1) if yr is not None else None,
            terms_completeness=(
                FULL_TERMS if with_years else DOWN_PAYMENT_ONLY
            ),
        )
        for name, projects, dp, yr, with_years in session.execute(stmt).all()
    ]

    # Ordered by completeness first, so the list never implies that a developer
    # publishing only a down payment beats one publishing a whole plan. Within a
    # group the order is easiest-first, which is the comparison that means
    # something.
    # `completeness` exists because the groups are unbalanced: with more
    # full-terms developers than `limit` allows, the smaller group would be
    # reported in `segments` and be unreachable in `results`.
    if completeness:
        results = [r for r in rows if r.terms_completeness == completeness][:limit]
    else:
        results = [r for r in rows if r.terms_completeness == FULL_TERMS][:limit]
        results += [r for r in rows if r.terms_completeness == DOWN_PAYMENT_ONLY][
            : max(0, limit - len(results))
        ]

    market = _scoped(
        select(func.avg(down_payment), func.avg(years)).where(down_payment.isnot(None)),
        source,
        zone,
        dedup,
    )
    mdp, myr = session.execute(market).one()
    segments = {
        FULL_TERMS: sum(1 for r in rows if r.terms_completeness == FULL_TERMS),
        DOWN_PAYMENT_ONLY: sum(
            1 for r in rows if r.terms_completeness == DOWN_PAYMENT_ONLY
        ),
    }
    return PaymentTermsResponse(
        meta=_meta(
            session,
            "payment-terms",
            source,
            dedup,
            zone=zone,
            # Terms live in the raw source payload and most projects publish
            # none, so this is the narrowest denominator of the seven.
            included_where=down_payment.isnot(None),
            reason="no published down payment",
        ),
        source=source,
        market_avg_down_payment_pct=round(float(mdp), 1) if mdp is not None else None,
        market_avg_installment_years=round(float(myr), 1) if myr is not None else None,
        segments=segments,
        note=(
            "Grouped by terms_completeness, easiest-first within each group. "
            "Only Nawy publishes installment years, so a developer seen only on "
            "Property Finder cannot reach down_payment_and_installments — that is "
            "missing data, not a worse plan. Do not rank across the two groups."
        ),
        results=results,
    )
