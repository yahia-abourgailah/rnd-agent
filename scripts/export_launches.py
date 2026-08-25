"""Export launches to an Excel workbook.

    python scripts/export_launches.py                    # launches only
    python scripts/export_launches.py --scope inventory  # everything on sale

Two scopes. is_launch now means launch — it was narrowed on 2026-08-25, having
previously flagged every under-construction Property Finder project.

    launch     projects.is_launch — Nawy's curated new-launches page, plus
               Property Finder projects yet to break ground. ~98 projects.
    inventory  Those plus everything under construction. ~952 — open
               inventory, not launches.

Property Finder publishes no launch signal at all: constructionPhase only ever
holds under_construction, completed or not_started, salesStartDate is never
populated, and constructionProgress is always null. "Construction not started"
is the closest proxy it offers and is labelled as such rather than merged into
one launch count.

Either scope resolves the flag through canonical_id: usually only one source
flags a project, and when the other wins canonical the flag sits on the
duplicate a naive filter drops.
"""

import argparse
import sys
from datetime import UTC, datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import text

from db.engine import session_scope

#: What counts as in scope, per source. `launch` trusts only Nawy's curated
#: page and Property Finder's not-yet-built projects; `inventory` takes the
#: is_launch flag at face value, which on Property Finder means under
#: construction.
SCOPES = {
    "launch": "p.is_launch",
    "inventory": (
        "(s.name = 'nawy' AND p.is_launch) OR "
        "(s.name = 'property_finder' AND p.raw->>'constructionPhase' "
        "IN ('not_started', 'under_construction'))"
    ),
}

#: How each row qualified, so a reader can tell a curated launch from a
#: proxy rather than seeing one undifferentiated 'launch' column.
SIGNAL = (
    "CASE WHEN s.name = 'nawy' AND p.is_launch "
    "          THEN 'Nawy new-launches page' "
    "     WHEN s.name = 'property_finder' "
    "          AND p.raw->>'constructionPhase' = 'not_started' "
    "          THEN 'Property Finder: construction not started' "
    "     WHEN s.name = 'property_finder' "
    "          AND p.raw->>'constructionPhase' = 'under_construction' "
    "          THEN 'Property Finder: under construction' END"
)

#: One row per real launch. Attributes come from the canonical row; the source
#: columns describe every row that resolves onto it.
DEDUPED = """
    WITH launch_ids AS (
        SELECT DISTINCT coalesce(p.canonical_id, p.id) AS canonical_id
        FROM projects p JOIN sources s ON s.id = p.source_id
        WHERE {scope}
    )
    SELECT c.id::text                                        AS project_id,
           c.name                                            AS project,
           d.name                                            AS developer,
           coalesce(ca.name, a.name)                         AS zone,
           CASE WHEN a.canonical_id IS NOT NULL THEN ca.city ELSE a.city END AS city,
           c.min_price                                       AS entry_price_egp,
           c.currency,
           array_to_string(c.property_types, ', ')           AS property_types,
           c.delivery_date                                   AS delivery_year,
           string_agg(DISTINCT s.name, ', ' ORDER BY s.name) AS listed_on,
           string_agg(DISTINCT {signal}, ', ')                AS launch_signal,
           count(DISTINCT am.name)                           AS amenities,
           string_agg(DISTINCT am.name, ', ' ORDER BY am.name) AS amenity_list,
           (c.first_seen_at AT TIME ZONE 'UTC') AS first_seen_utc
    FROM launch_ids l
    JOIN projects c ON c.id = l.canonical_id
    JOIN projects p ON coalesce(p.canonical_id, p.id) = c.id
    JOIN sources  s ON s.id = p.source_id
    LEFT JOIN developers d ON d.id = c.developer_id
    LEFT JOIN areas a  ON a.id = c.area_id
    LEFT JOIN areas ca ON ca.id = a.canonical_id
    LEFT JOIN project_amenities pa ON pa.project_id = p.id
    LEFT JOIN amenities am ON am.id = pa.amenity_id
    GROUP BY c.id, c.name, d.name, coalesce(ca.name, a.name),
             CASE WHEN a.canonical_id IS NOT NULL THEN ca.city ELSE a.city END,
             c.min_price, c.currency, c.property_types, c.delivery_date, c.first_seen_at
    ORDER BY c.min_price DESC NULLS LAST, c.name
"""

#: Every row each source flags, before dedup. Shows the overlap the sheet above
#: collapses.
PER_SOURCE = """
    SELECT s.name                                  AS source,
           p.name                                  AS project,
           d.name                                  AS developer,
           coalesce(ca.name, a.name)               AS zone,
           p.min_price                             AS entry_price_egp,
           array_to_string(p.property_types, ', ') AS property_types,
           p.delivery_date                         AS delivery_year,
           {signal} AS launch_signal,
           CASE WHEN p.canonical_id IS NULL THEN 'canonical' ELSE 'duplicate' END AS row_role,
           p.external_ref                          AS source_ref,
           (p.first_seen_at AT TIME ZONE 'UTC') AS first_seen_utc
    FROM projects p
    JOIN sources s ON s.id = p.source_id
    LEFT JOIN developers d ON d.id = p.developer_id
    LEFT JOIN areas a  ON a.id = p.area_id
    LEFT JOIN areas ca ON ca.id = a.canonical_id
    WHERE {scope}
    ORDER BY s.name, p.min_price DESC NULLS LAST, p.name
"""

HEADER_FILL = PatternFill("solid", fgColor="14566B")
HEADER_FONT = Font(color="FFFFFF", bold=True)
MONEY = "#,##0"
#: Wide free-text columns that would otherwise blow the auto-width out.
CAPPED = {"amenity_list", "property_types", "project", "developer"}


def _write(sheet, rows, headers) -> None:
    sheet.append(headers)
    for cell in sheet[1]:
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
    for row in rows:
        sheet.append(list(row))

    sheet.freeze_panes = "A2"
    sheet.auto_filter.ref = sheet.dimensions

    for index, header in enumerate(headers, start=1):
        letter = get_column_letter(index)
        longest = max(
            [len(header)] + [len(str(r[index - 1] or "")) for r in rows] or [len(header)]
        )
        sheet.column_dimensions[letter].width = min(
            22 if header in CAPPED else 40, max(11, longest + 2)
        )
        if "price" in header:
            for cell in sheet[letter][1:]:
                cell.number_format = MONEY
        if header == "amenity_list":
            for cell in sheet[letter][1:]:
                cell.alignment = Alignment(wrap_text=False)


def _notes(sheet, scope: str, deduped: int, per_source: list) -> None:
    by_source: dict[str, int] = {}
    for row in per_source:
        by_source[row[0]] = by_source.get(row[0], 0) + 1

    lines = [
        ("Launches export", ""),
        ("Scope", scope),
        ("Generated", datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")),
        ("", ""),
        ("Unique launches (deduplicated)", deduped),
        *[(f"Flagged by {name}", count) for name, count in sorted(by_source.items())],
        ("", ""),
        ("READ THIS BEFORE QUOTING ANY NUMBER", ""),
        (
            "Property Finder publishes no launch signal.",
            "Its constructionPhase field only ever holds under_construction, "
            "completed or not_started. There is no pre-launch or launch value, "
            "salesStartDate is never populated, and constructionProgress is "
            "always null. So Property Finder cannot tell us what launched — only "
            "what is being built.",
        ),
        (
            "Which is why scope matters.",
            "scope=launch counts Nawy's curated new-launches page plus Property "
            "Finder projects whose construction has not started. scope=inventory "
            "counts everything the is_launch flag marks, which on the Property "
            "Finder side is every under-construction project — that is open "
            "inventory, not launches, and it is roughly ten times larger.",
        ),
        (
            "The launch_signal column says how each row qualified.",
            "'Nawy new-launches page' is a curated launch. 'Property Finder: "
            "construction not started' is a proxy — a project not yet built, "
            "which is usually but not always newly launched. Do not merge the "
            "two into one number without saying so.",
        ),
        (
            "Deduplicated, not summed.",
            "A project both sources list appears once here. The per-source sheet "
            "shows the raw rows, where the same project can appear twice.",
        ),
        (
            "The flag is read through canonical_id.",
            "Usually only one source flags a given project. When the other source "
            "wins canonical, the flag sits on the duplicate row, and filtering it "
            "out loses the launch.",
        ),
        (
            "Entry price, not average price.",
            "min_price is the cheapest listed unit, in EGP. Blank means the source "
            "publishes no price. Blank is not zero.",
        ),
        (
            "Amenities are Property Finder only.",
            "Nawy publishes none, so 0 means no source listed facilities for that "
            "project, not that it has none.",
        ),
        (
            "This is a snapshot.",
            "Collection runs periodically; these figures are as of the generation "
            "timestamp above and will drift.",
        ),
    ]
    for label, value in lines:
        sheet.append([label, value])

    sheet.column_dimensions["A"].width = 44
    sheet.column_dimensions["B"].width = 100
    for row in sheet.iter_rows(min_col=2, max_col=2):
        for cell in row:
            cell.alignment = Alignment(wrap_text=True, vertical="top")
    for bold_row in (1, 7):
        sheet.cell(row=bold_row, column=1).font = Font(bold=True, size=12)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="launches.xlsx", help="Output .xlsx path")
    parser.add_argument(
        "--scope",
        default="launch",
        choices=sorted(SCOPES),
        help="launch: curated launches only. inventory: everything on sale.",
    )
    args = parser.parse_args()
    scope = SCOPES[args.scope]

    with session_scope() as session:
        deduped = session.execute(text(DEDUPED.format(scope=scope, signal=SIGNAL)))
        deduped_headers = list(deduped.keys())
        deduped_rows = deduped.all()

        per_source = session.execute(
            text(PER_SOURCE.format(scope=scope, signal=SIGNAL))
        )
        per_source_headers = list(per_source.keys())
        per_source_rows = per_source.all()

    book = Workbook()
    _notes(book.active, args.scope, len(deduped_rows), per_source_rows)
    book.active.title = "Read me"
    _write(book.create_sheet("Launches"), deduped_rows, deduped_headers)
    _write(book.create_sheet("By source (raw)"), per_source_rows, per_source_headers)

    out = Path(args.out)
    book.save(out)
    print(f"{out}  —  {len(deduped_rows)} unique launches, {len(per_source_rows)} source rows")


if __name__ == "__main__":
    main()
