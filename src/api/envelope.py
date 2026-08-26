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
from api.registry import deprecated_fields, formula_versions
from db.tables import Availability, Project, Source

#: Derived from the metric registry, which is the single definition of every
#: published metric. Kept as module-level names because callers and tests refer
#: to them; the values live in api/registry.py.
FORMULA_VERSIONS: dict[str, str] = formula_versions()
DEPRECATED_FIELDS: dict[str, dict[str, str]] = deprecated_fields()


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
