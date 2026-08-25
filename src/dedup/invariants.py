"""What must be true after deduplication, checked every run.

Canonicalisation is load-bearing: all seven insight endpoints filter on
canonical_id, so a broken link silently changes every published number rather
than raising anything. These are the assertions that turn that into a loud
failure.

Pure — the checks take plain rows and counts, so each one can be shown to fail
on deliberately corrupted input without a database.
"""

from dataclasses import dataclass

#: Run-over-run tolerances. A catalogue that moves more than this in one run has
#: either had a real market event or a broken scrape, and the two are worth
#: telling apart by hand.
PROJECT_DRIFT_TOLERANCE = 0.10
DEVELOPER_DRIFT_TOLERANCE = 0.25


@dataclass(frozen=True)
class Violation:
    """One broken invariant, named so a log line is actionable on its own."""

    invariant: str
    detail: str
    count: int = 1

    def __str__(self) -> str:
        return f"{self.invariant}: {self.detail}"


def dangling_links(rows: list[tuple]) -> list[Violation]:
    """A duplicate pointing at a row that does not exist.

    The FK is ON DELETE SET NULL, so this should be impossible from the database
    alone — which is exactly why it is worth asserting: if it appears, something
    wrote canonical_id outside the normal path.
    """
    ids = {row_id for row_id, _ in rows}
    dangling = sorted(
        (str(row_id), str(canonical))
        for row_id, canonical in rows
        if canonical and canonical not in ids
    )
    if not dangling:
        return []
    row, target = dangling[0]
    return [
        Violation(
            "dangling_canonical",
            f"{len(dangling)} row(s) point at a missing canonical, "
            f"e.g. {row} -> {target}",
            len(dangling),
        )
    ]


def chained_links(rows: list[tuple]) -> list[Violation]:
    """A duplicate whose canonical is itself a duplicate.

    The matcher's union-find always points at a root, so a chain means the
    resolver regressed. Following chains at read time would hide that; refusing
    them surfaces it.
    """
    canonical_of = dict(rows)
    chained = sorted(
        str(row_id)
        for row_id, canonical in rows
        if canonical and canonical_of.get(canonical)
    )
    if not chained:
        return []
    return [
        Violation(
            "canonical_chain",
            f"{len(chained)} row(s) point at a canonical that is itself a "
            f"duplicate, e.g. {chained[0]}",
            len(chained),
        )
    ]


def self_links(rows: list[tuple]) -> list[Violation]:
    """A row pointing at itself. A CHECK constraint forbids it; asserted anyway
    because a row that is its own canonical is invisible to every dedup filter."""
    selves = sorted(str(row_id) for row_id, canonical in rows if canonical == row_id)
    if not selves:
        return []
    return [
        Violation("self_canonical", f"{len(selves)} row(s) are their own canonical", len(selves))
    ]


def partition_holds(entity: str, total: int, canonical: int, duplicates: int) -> list[Violation]:
    """Every row is either canonical or a duplicate, and nothing is both."""
    if canonical + duplicates == total:
        return []
    return [
        Violation(
            "partition_mismatch",
            f"{entity}: {canonical} canonical + {duplicates} duplicates != {total} total",
        )
    ]


def drift(label: str, previous: int, current: int, tolerance: float) -> list[Violation]:
    """Flag a run-over-run swing large enough to be a broken scrape.

    Compared within one source: sources run on different cadences, so a global
    comparison flags every run where only one source collected.
    """
    if previous <= 0:
        return []
    change = (current - previous) / previous
    if abs(change) <= tolerance:
        return []
    return [
        Violation(
            "count_drift",
            f"{label} moved {change:+.1%} run-over-run ({previous} -> {current}), "
            f"beyond the {tolerance:.0%} tolerance",
        )
    ]
