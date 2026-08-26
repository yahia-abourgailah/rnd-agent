"""Expected values, resolved from the database at run time.

Cases used to hardcode counts — 2663 projects, 592 launches — and went stale
twice: once when the catalogue was recollected, and again when is_launch was
narrowed from open inventory to actual launches. A suite asserting figures that
are no longer true is worse than none, because it fails for the wrong reason and
gets muted.

A case now writes {{scoped_projects}} and this resolves it against the same
catalogue the agent is querying. The check stays exact — the agent must produce
the right number — but "right" is computed rather than remembered.

The SQL here is deliberately written out rather than reusing api/queries.py: it
is the independent statement of what the answer should be, and sharing the
implementation under test would make the eval agree with a bug.
"""

import re

from sqlalchemy import text

from db.engine import session_scope

PLACEHOLDER = re.compile(r"\{\{(\w+)\}\}")

#: One statement per placeholder, each returning a single value.
QUERIES: dict[str, str] = {
    "scoped_projects": "SELECT count(*) FROM projects WHERE canonical_id IS NULL",
    "raw_projects": "SELECT count(*) FROM projects",
    "launches": "SELECT count(*) FROM projects WHERE is_launch AND canonical_id IS NULL",
    "unique_developers": "SELECT count(*) FROM developers WHERE canonical_id IS NULL",
    "raw_developers": "SELECT count(*) FROM developers",
    "units": "SELECT count(*) FROM units",
    "amenities": "SELECT count(*) FROM amenities",
    "new_cairo_projects": """
        SELECT count(*) FROM projects p
        JOIN areas a ON a.id = p.area_id
        LEFT JOIN areas ca ON ca.id = a.canonical_id
        WHERE p.canonical_id IS NULL AND coalesce(ca.name, a.name) = 'New Cairo'
    """,
    "top_developer_projects": """
        SELECT count(*) FROM projects p
        WHERE p.canonical_id IS NULL AND p.developer_id IS NOT NULL
        GROUP BY p.developer_id ORDER BY count(*) DESC LIMIT 1
    """,
}


def resolve() -> dict[str, str]:
    """{placeholder: value as the agent would write it}."""
    with session_scope() as session:
        return {
            name: str(session.scalar(text(sql)))
            for name, sql in QUERIES.items()
        }


def fill(value: str, truth: dict[str, str]) -> str:
    """Substitute {{placeholders}}, failing loudly on an unknown one.

    Loudly because a silent pass-through would compare the agent's answer
    against the literal text "{{typo}}", which never matches and reads as a
    model failure rather than a broken case.
    """

    def _one(match: re.Match) -> str:
        name = match.group(1)
        if name not in truth:
            raise KeyError(
                f"Unknown placeholder {{{{{name}}}}}. Known: {sorted(truth)}"
            )
        return truth[name]

    return PLACEHOLDER.sub(_one, value)
