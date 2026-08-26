"""Building a response envelope against the database.

The arithmetic lives in api/coverage.py and stays pure; this supplies the two
facts it cannot know — how large the scoped set is, and when the catalogue was
last collected.

Every insights endpoint narrows the scoped set in its own way, so each passes
the condition that defines "counted" and the phrase that explains the rest.
"""

from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from api.coverage import Meta, build_meta
from api.queries import scoped
from db.tables import Availability, Project, Source

#: Bumped when an endpoint's arithmetic changes, so a caller can tell a moved
#: number from a moved market. Seeded here; it moves into the metric registry
#: when that exists.
FORMULA_VERSIONS: dict[str, str] = {
    "market-share": "market-share-v1",
    "listing-share": "market-share-v1",
    "zones": "zones-v1",
    "price-distribution": "price-distribution-v1",
    "property-mix": "property-mix-v1",
    "delivery-pipeline": "delivery-pipeline-v1",
    "whitespace": "whitespace-v1",
    "payment-terms": "payment-terms-v1",
    "product-gaps": "product-gaps-v1",
    "comparable-zones": "comparable-zones-v1",
}

#: Fields whose name described something other than what they hold, and what
#: replaces each. Both are populated for one release so nothing breaks mid-sprint;
#: the response advertises the mapping so a client can migrate without reading a
#: changelog. Remove the old names — and this table — after that window.
#:
#: "market share" was the worst of them: it counts listings, not sales, revenue
#: or units, so it measured presence and was read as size.
DEPRECATED_FIELDS: dict[str, dict[str, str]] = {
    "market-share": {"market_share_pct": "listing_share_pct"},
    "listing-share": {"market_share_pct": "listing_share_pct"},
    "zones": {
        "min_price": "lowest_entry_price",
        "median_price": "median_entry_price",
        "max_price": "highest_entry_price",
    },
    "whitespace": {"median_price": "median_entry_price"},
    "price-distribution": {"total_projects": "projects_with_price"},
}


def scoped_project_count(
    session: Session, source: str | None, zone: str | None, dedup: bool
) -> int:
    """How many projects the endpoint's filters admit, before it narrows further."""
    return (
        session.scalar(scoped(select(func.count(Project.id)), source, zone, dedup)) or 0
    )


def last_captured_at(session: Session, source: str | None) -> datetime | None:
    """The most recent snapshot, so the response can state its own age.

    Scoped to the source when one is filtered: a stale Property Finder behind a
    fresh Nawy should not report as fresh just because something ran.
    """
    stmt = select(func.max(Availability.snapshot_at))
    if source:
        stmt = stmt.where(
            Availability.source_id.in_(select(Source.id).where(Source.name == source))
        )
    return session.scalar(stmt)


def meta_for(
    session: Session,
    *,
    endpoint: str,
    source: str | None,
    zone: str | None = None,
    dedup: bool,
    included_where=None,
    included: int | None = None,
    reason: str | None = None,
) -> Meta:
    """The envelope for one response.

    `included_where` is what the endpoint actually counts — projects with a
    price, with a delivery date, with published terms. Omit it when the endpoint
    counts everything in scope. `reason` names the exclusion in the caller's own
    words, because only the endpoint knows why it dropped a row.

    `included` is for endpoints whose exclusion is not a property of a project:
    whitespace drops whole zones for being too thin, which no row-level
    predicate expresses.
    """
    total = scoped_project_count(session, source, zone, dedup)
    if included is not None:
        pass
    elif included_where is None:
        included = total
    else:
        included = (
            session.scalar(
                scoped(
                    select(func.count(Project.id)).where(included_where),
                    source,
                    zone,
                    dedup,
                )
            )
            or 0
        )

    return build_meta(
        scoped=total,
        included=included,
        reasons={reason: total - included} if reason else None,
        captured_at=last_captured_at(session, source),
        now=datetime.now(UTC),
        formula_version=FORMULA_VERSIONS[endpoint],
        deprecated_fields=DEPRECATED_FIELDS.get(endpoint, {}),
        dedup=dedup,
        source=source,
        zone=zone,
    )
