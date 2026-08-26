"""Insights endpoints — aggregate views over the relational catalogue for the
CRM dashboard and ad-hoc R&D analysis. Read-only."""

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import Float, case, cast, func, select
from sqlalchemy.orm import Session

from api.calculations import (
    PRICE_BRACKETS,
    bracket_distribution,
    classify_concentration,
    hhi,
    round_money,
    round_rate,
    share_pct,
)
from api.dependencies import get_session
from api.envelope import meta_for
from api.product_gaps import DEFAULT_MIN_ZONES, GAP, Combination, find_gaps
from api.queries import canonical_area_city, canonical_area_name, join_areas, scoped as _scoped
from api.registry import REGISTRY
from api.schemas import (
    ComparableZoneRow,
    ComparableZonesResponse,
    DeliveryPipelineResponse,
    DeliveryYearRow,
    GlossaryResponse,
    MarketShareResponse,
    MarketShareRow,
    MetaOut,
    MetricDefinition,
    PaymentTermsResponse,
    PaymentTermsRow,
    PriceBracketRow,
    PriceDistributionResponse,
    ProductGapRow,
    ProductGapsResponse,
    PropertyMixResponse,
    PropertyTypeRow,
    WhitespaceResponse,
    WhitespaceRow,
    ZoneRow,
    ZonesResponse,
)
from api.similarity import ZoneProfile, compare
from api.whitespace import DEFAULT_COMPETITION_WEIGHT, ZoneStat, score_zones
from db.tables import Developer, Project, Unit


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
            listing_share_pct=share_pct(n, total),
            market_share_pct=share_pct(n, total),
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


def _developer_shares(
    session, source, zone, dedup, zones: list[str]
) -> dict[str, list[int]]:
    """{zone: [projects per developer]}, the input HHI needs.

    Fetched as counts and squared in Python rather than in SQL: the arithmetic
    is the part worth testing, and the row count here is one per (zone,
    developer) — small enough that the round trip costs nothing.
    """
    if not zones:
        return {}
    stmt = _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                Project.developer_id,
                func.count(Project.id).label("n"),
            ).select_from(Project)
        )
        .where(Project.developer_id.isnot(None))
        .group_by(canonical_area_name(), Project.developer_id),
        source,
        zone,
        dedup,
        areas_joined=True,
    ).having(canonical_area_name().in_(zones))

    shares: dict[str, list[int]] = {}
    for name, _developer, count in session.execute(stmt).all():
        shares.setdefault(name, []).append(count)
    return shares


def _median_price_per_sqm(
    session, source, zone, dedup, zones: list[str]
) -> dict[str, tuple[float | None, int]]:
    """{zone: (median EGP/sqm, units behind it)}.

    Median rather than a range: about 1% of unit areas are wrong enough to put
    the extremes at 1 and 1,500,000 per sqm, which a min/max would report as
    fact. Only Nawy publishes areas, so a Property-Finder-only zone gets nothing
    — that is missing data, not a zone without prices.
    """
    if not zones:
        return {}
    per_sqm = Unit.price / func.nullif(Unit.unit_area_sqm, 0)
    stmt = _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                func.percentile_cont(0.5).within_group(per_sqm.asc()),
                func.count(Unit.id),
            ).select_from(Project)
        )
        .join(Unit, Unit.project_id == Project.id)
        .where(Unit.price.isnot(None), Unit.unit_area_sqm > 0)
        .group_by(canonical_area_name()),
        source,
        zone,
        dedup,
        areas_joined=True,
    ).having(canonical_area_name().in_(zones))

    return {name: (median, count) for name, median, count in session.execute(stmt).all()}


@router.get("/zones", response_model=ZonesResponse)
def zones(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    limit: int = Query(20, ge=1, le=100),
    session: Session = Depends(get_session),
) -> ZonesResponse:
    """Per-zone summary: activity, competition, launches, prices.

    Competition is reported two ways. `developers` is intuitive; `hhi` is
    correct. A zone with 40 developers where one holds 60% of projects is not
    competitive, and the count alone says it is — Somabay has 4 developers and
    an HHI of 0.76.
    """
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

    rows = session.execute(stmt).all()
    wanted = [name for name, *_ in rows]
    shares = _developer_shares(session, source, zone, dedup, wanted)
    per_sqm = _median_price_per_sqm(session, source, zone, dedup, wanted)

    results = [
        ZoneRow(
            zone=name,
            city=city,
            projects=projects,
            developers=developers,
            launches=launches,
            lowest_entry_price=round_money(minp),
            median_entry_price=round_money(med),
            highest_entry_price=round_money(maxp),
            min_price=round_money(minp),
            median_price=round_money(med),
            max_price=round_money(maxp),
            hhi=(index := hhi(shares.get(name, []))),
            concentration=classify_concentration(index),
            median_price_per_sqm=round_money(per_sqm.get(name, (None, 0))[0]),
            units_measured=per_sqm.get(name, (None, 0))[1],
        )
        for name, city, projects, developers, launches, minp, med, maxp in rows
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


@router.get("/price-distribution", response_model=PriceDistributionResponse)
def price_distribution(
    source: str | None = Query(None, description="Filter by source name"),
    zone: str | None = Query(None, description="Filter by area/zone name"),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    session: Session = Depends(get_session),
) -> PriceDistributionResponse:
    """How the market splits across price brackets (starting price, EGP)."""
    # Built from PRICE_BRACKETS so the SQL and the Python cannot drift into
    # disagreeing about where a boundary sits.
    bracket = case(
        *(
            (Project.min_price < upper, name)
            for name, upper in PRICE_BRACKETS
            if upper is not None
        ),
        else_=PRICE_BRACKETS[-1][0],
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
        PriceBracketRow(bracket=name, projects=projects, pct=pct)
        for name, projects, pct in bracket_distribution(counts)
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
            median_entry_price=round_money(z.median_entry_price),
            median_price=round_money(z.median_entry_price),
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
            avg_down_payment_pct=round_rate(dp),
            avg_installment_years=round_rate(yr),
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
        market_avg_down_payment_pct=round_rate(mdp),
        market_avg_installment_years=round_rate(myr),
        segments=segments,
        note=(
            "Grouped by terms_completeness, easiest-first within each group. "
            "Only Nawy publishes installment years, so a developer seen only on "
            "Property Finder cannot reach down_payment_and_installments — that is "
            "missing data, not a worse plan. Do not rank across the two groups."
        ),
        results=results,
    )


def _product_cells(session, source, dedup, zone=None):
    """(zone, property_type, price_band, projects) over priced projects.

    One row per (project, type) pair before grouping, because a project offering
    villas and townhouses belongs in both cells.
    """
    bracket = case(
        *(
            (Project.min_price < upper, name)
            for name, upper in PRICE_BRACKETS
            if upper is not None
        ),
        else_=PRICE_BRACKETS[-1][0],
    ).label("price_band")
    ptype = func.unnest(Project.property_types).label("property_type")

    return _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                ptype,
                bracket,
                Project.id,
            ).select_from(Project)
        ).where(Project.min_price.isnot(None)),
        source,
        zone,
        dedup,
        areas_joined=True,
    ).subquery()


@router.get("/product-gaps", response_model=ProductGapsResponse)
def product_gaps(
    zone: str = Query(..., description="The zone to examine. Required."),
    source: str | None = Query(None, description="Filter by source name"),
    min_zones: int = Query(
        DEFAULT_MIN_ZONES,
        ge=2,
        description="Zones a combination must appear in to count as established.",
    ),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    limit: int = Query(40, ge=1, le=200),
    session: Session = Depends(get_session),
) -> ProductGapsResponse:
    """What this zone does not offer that the market elsewhere does.

    "Few developers here" is far less actionable than "nobody here sells a
    10-20M townhouse, and twelve other zones do". Reported at the product level:
    property type against price band.

    An empty cell alone means nothing — 84% of the zone x type x band grid is
    empty, because most products only suit some places. Only combinations the
    market has proven in `min_zones` or more zones are compared.
    """
    cells = _product_cells(session, source, dedup)
    market_rows = session.execute(
        select(
            cells.c.property_type,
            cells.c.price_band,
            func.count(func.distinct(cells.c.zone)),
            func.count(cells.c.id),
        )
        .group_by(cells.c.property_type, cells.c.price_band)
        .having(func.count(func.distinct(cells.c.zone)) >= min_zones)
    ).all()

    local = _product_cells(session, source, dedup, zone=zone)
    here = {
        (ptype, band): count
        for ptype, band, count in session.execute(
            select(local.c.property_type, local.c.price_band, func.count(local.c.id))
            .group_by(local.c.property_type, local.c.price_band)
        ).all()
    }
    projects_in_zone = (
        session.scalar(_scoped(select(func.count(Project.id)), source, zone, dedup)) or 0
    )

    rows = find_gaps(
        [
            Combination(
                property_type=ptype,
                price_band=band,
                zones_offering=zones_offering,
                projects_market=projects_market,
            )
            for ptype, band, zones_offering, projects_market in market_rows
        ],
        here,
    )
    gaps = sum(1 for row in rows if row.status == GAP)

    return ProductGapsResponse(
        meta=_meta(
            session,
            "product-gaps",
            source,
            dedup,
            zone=zone,
            included_where=Project.min_price.isnot(None),
            reason="no published price, so no price band",
        ),
        zone=zone,
        source=source,
        projects_in_zone=projects_in_zone,
        established_combinations=len(rows),
        gaps=gaps,
        note=(
            "A gap is a combination offered in at least "
            f"{min_zones} zones and absent here. It says the product is unserved "
            "in this zone, NOT that it would sell: an inland zone with no chalets "
            "is a mismatch, not an opportunity. Demand needs absorption data, "
            "which needs snapshot history."
        ),
        results=[ProductGapRow(**row.__dict__) for row in rows[:limit]],
    )


def _zone_profiles(session, source, dedup, min_projects: int) -> list[ZoneProfile]:
    """Every zone reduced to what makes it comparable.

    Four queries rather than one: price, mix, concentration and delivery
    aggregate at different grains, and forcing them into a single statement
    would need nested aggregates that are harder to read than four small ones.
    """
    base = _scoped(
        join_areas(
            select(
                canonical_area_name().label("zone"),
                func.count(Project.id).label("projects"),
                func.percentile_cont(0.5)
                .within_group(Project.min_price.asc())
                .label("median_price"),
                func.percentile_cont(0.5)
                .within_group(cast(Project.delivery_date, Float).asc())
                .label("median_year"),
            ).select_from(Project)
        )
        .group_by(canonical_area_name())
        .having(func.count(Project.id) >= min_projects),
        source,
        None,
        dedup,
        areas_joined=True,
    )
    rows = session.execute(base).all()
    zones = [name for name, *_ in rows]
    shares = _developer_shares(session, source, None, dedup, zones)

    cells = _product_cells(session, source, dedup)
    mix_rows = session.execute(
        select(cells.c.zone, cells.c.property_type, func.count(cells.c.id))
        .where(cells.c.zone.in_(zones))
        .group_by(cells.c.zone, cells.c.property_type)
    ).all()
    totals: dict[str, int] = {}
    counts: dict[str, dict[str, int]] = {}
    for name, ptype, count in mix_rows:
        counts.setdefault(name, {})[ptype] = count
        totals[name] = totals.get(name, 0) + count

    return [
        ZoneProfile(
            zone=name,
            projects=projects,
            median_entry_price=float(median_price) if median_price else None,
            product_mix={
                ptype: count / totals[name]
                for ptype, count in counts.get(name, {}).items()
            },
            hhi=hhi(shares.get(name, [])),
            median_delivery_year=float(median_year) if median_year else None,
        )
        for name, projects, median_price, median_year in rows
    ]


@router.get("/comparable-zones", response_model=ComparableZonesResponse)
def comparable_zones(
    zone: str = Query(..., description="The zone to find comparators for. Required."),
    source: str | None = Query(None, description="Filter by source name"),
    min_projects: int = Query(
        5, ge=1, description="Ignore zones too thin to characterise"
    ),
    cheaper_only: bool = Query(
        False, description="Return only zones with a lower median entry price"
    ),
    dedup: bool = Query(True, description="Count unique (deduped) projects only"),
    limit: int = Query(10, ge=1, le=50),
    session: Session = Depends(get_session),
) -> ComparableZonesResponse:
    """Zones resembling this one, and in what respects.

    The question managers ask is "what is like New Cairo but cheaper", which a
    cluster label cannot answer — it says two zones are alike without saying how
    alike, in what way, or which is cheaper. Every row carries its per-dimension
    scores and a price ratio, so the weighting can be argued with rather than
    trusted.
    """
    profiles = _zone_profiles(session, source, dedup, min_projects)
    reference = next((p for p in profiles if p.zone.lower() == zone.lower()), None)
    if reference is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=(
                f"No zone {zone!r} with at least {min_projects} projects. "
                "Zone names come from /insights/zones."
            ),
        )

    ranked = compare(reference, profiles)
    if cheaper_only:
        ranked = [row for row in ranked if row.price_ratio and row.price_ratio < 1]

    return ComparableZonesResponse(
        meta=_meta(
            session,
            "comparable-zones",
            source,
            dedup,
            zone=zone,
        ),
        zone=reference.zone,
        source=source,
        reference_median_entry_price=round_money(reference.median_entry_price),
        note=(
            "Similarity weights product mix 35%, entry price 30%, concentration "
            "20% and delivery horizon 15%, over whichever dimensions both zones "
            "could be compared on — an absent one is dropped, not scored zero. "
            "It measures resemblance, not substitutability: two zones can look "
            "alike and serve entirely different buyers."
        ),
        results=[
            ComparableZoneRow(
                zone=row.zone,
                projects=row.projects,
                similarity=row.similarity,
                scores=row.scores,
                median_entry_price=round_money(row.median_entry_price),
                price_ratio=row.price_ratio,
                hhi=row.hhi,
                median_delivery_year=row.median_delivery_year,
            )
            for row in ranked[:limit]
        ],
    )


@router.get("/glossary", response_model=GlossaryResponse)
def glossary() -> GlossaryResponse:
    """What every metric on this API means.

    Served from the same registry the endpoints read their versions and
    deprecations from, so a definition cannot be right here and wrong in a
    tooltip. No database, no key-specific scoping — it describes the API rather
    than the data.
    """
    return GlossaryResponse(
        note=(
            "One entry per metric. `exclusions` is usually the surprising part: "
            "several endpoints narrow their denominator differently, and a chart "
            "that omits that reads as covering the whole market."
        ),
        metrics=[
            MetricDefinition(**metric.__dict__) for metric in REGISTRY.values()
        ],
    )
