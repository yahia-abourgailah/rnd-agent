"""Running the dedup invariants against the live catalogue.

The checks themselves live in dedup/invariants.py and stay pure; this supplies
the rows and counts they need, so the only thing here is querying.
"""

import logging

from sqlalchemy import func, select

from db.engine import session_scope
from db.tables import Area, Availability, Developer, Project, Source
from dedup.invariants import (
    DEVELOPER_DRIFT_TOLERANCE,
    PROJECT_DRIFT_TOLERANCE,
    Violation,
    chained_links,
    dangling_links,
    drift,
    partition_holds,
    self_links,
)

logger = logging.getLogger(__name__)

_ENTITIES = {"projects": Project, "developers": Developer, "areas": Area}


def _structural(entity: str, table) -> list[Violation]:
    with session_scope() as session:
        rows = session.execute(select(table.id, table.canonical_id)).all()
        total = len(rows)
        canonical = sum(1 for _, link in rows if link is None)

    pairs = [(row_id, link) for row_id, link in rows]
    return [
        *dangling_links(pairs),
        *chained_links(pairs),
        *self_links(pairs),
        *partition_holds(entity, total, canonical, total - canonical),
    ]


def _last_two_runs(session, source_id: int) -> list[int]:
    """Projects seen in each of this source's two most recent runs, oldest first.

    Taken from availability rather than a counters table: it already records one
    row per project per run, which is exactly the history this needs.
    """
    recent = (
        select(Availability.snapshot_at)
        .where(Availability.source_id == source_id)
        .group_by(Availability.snapshot_at)
        .order_by(Availability.snapshot_at.desc())
        .limit(2)
        .subquery()
    )
    counts = session.execute(
        select(
            Availability.snapshot_at,
            func.count(func.distinct(Availability.project_id)),
        )
        .where(
            Availability.source_id == source_id,
            Availability.snapshot_at.in_(select(recent.c.snapshot_at)),
        )
        .group_by(Availability.snapshot_at)
        .order_by(Availability.snapshot_at)
    ).all()
    return [count for _, count in counts]


def _drift() -> list[Violation]:
    """Run-over-run movement, per source.

    Per source because they run on different cadences: a global comparison
    flags every run in which only one source collected.
    """
    violations: list[Violation] = []
    with session_scope() as session:
        sources = session.execute(select(Source.id, Source.name)).all()
        for source_id, name in sources:
            counts = _last_two_runs(session, source_id)
            if len(counts) < 2:
                continue
            violations += drift(
                f"{name} projects", counts[0], counts[1], PROJECT_DRIFT_TOLERANCE
            )
    return violations


def _developer_drift() -> list[Violation]:
    """The largest developer's share, as a proxy for a dedup collapse.

    A matcher that over-merges shows up as one developer absorbing the
    catalogue long before any total moves.
    """
    with session_scope() as session:
        biggest = session.execute(
            select(Developer.name, func.count(Project.id))
            .join(Project, Project.developer_id == Developer.id)
            .where(Project.canonical_id.is_(None))
            .group_by(Developer.id, Developer.name)
            .order_by(func.count(Project.id).desc())
            .limit(1)
        ).first()
        total = session.scalar(
            select(func.count(Project.id)).where(Project.canonical_id.is_(None))
        )
    if not biggest or not total:
        return []

    name, count = biggest
    share = count / total
    if share <= DEVELOPER_DRIFT_TOLERANCE:
        return []
    return [
        Violation(
            "developer_concentration",
            f"{name} holds {share:.0%} of all projects, above the "
            f"{DEVELOPER_DRIFT_TOLERANCE:.0%} tolerance — check for over-merging",
        )
    ]


def check_dedup() -> list[Violation]:
    """Every invariant, run in one pass. Empty means the catalogue is sound."""
    violations: list[Violation] = []
    for entity, table in _ENTITIES.items():
        violations += _structural(entity, table)
    violations += _drift()
    violations += _developer_drift()

    for violation in violations:
        logger.error("dedup_invariant %s", violation)
    return violations
