"""Export launches to an Excel workbook.

    python scripts/export_launches.py [--out launches.xlsx]

Three sheets: one deduplicated row per real launch, the raw per-source rows
behind it, and the caveats that decide whether a number in here can be quoted.

A launch is a project either source currently flags as one. That flag is read
through canonical_id rather than off the canonical row: only one source usually
flags a given project, and when the other wins canonical the flag sits on the
duplicate that a naive filter drops — 594 launches instead of 952.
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

#: One row per real launch. Attributes come from the canonical row; the source
#: columns describe every row that resolves onto it.
DEDUPED = text("""
    WITH launch_ids AS (
        SELECT DISTINCT coalesce(canonical_id, id) AS canonical_id
        FROM projects WHERE is_launch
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
           string_agg(DISTINCT s.name, ', ' ORDER BY s.name)
             FILTER (WHERE p.is_launch)                      AS flagged_launch_by,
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
""")

#: Every row each source flags, before dedup. Shows the overlap the sheet above
#: collapses.
PER_SOURCE = text("""
    SELECT s.name                                  AS source,
           p.name                                  AS project,
           d.name                                  AS developer,
           coalesce(ca.name, a.name)               AS zone,
           p.min_price                             AS entry_price_egp,
           array_to_string(p.property_types, ', ') AS property_types,
           p.delivery_date                         AS delivery_year,
           CASE WHEN p.canonical_id IS NULL THEN 'canonical' ELSE 'duplicate' END AS row_role,
           p.external_ref                          AS source_ref,
           (p.first_seen_at AT TIME ZONE 'UTC') AS first_seen_utc
    FROM projects p
    JOIN sources s ON s.id = p.source_id
    LEFT JOIN developers d ON d.id = p.developer_id
    LEFT JOIN areas a  ON a.id = p.area_id
    LEFT JOIN areas ca ON ca.id = a.canonical_id
    WHERE p.is_launch
    ORDER BY s.name, p.min_price DESC NULLS LAST, p.name
""")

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


def _notes(sheet, deduped: int, per_source: list) -> None:
    by_source: dict[str, int] = {}
    for row in per_source:
        by_source[row[0]] = by_source.get(row[0], 0) + 1

    lines = [
        ("Launches export", ""),
        ("Generated", datetime.now(UTC).strftime("%Y-%m-%d %H:%M UTC")),
        ("", ""),
        ("Unique launches (deduplicated)", deduped),
        *[(f"Flagged by {name}", count) for name, count in sorted(by_source.items())],
        ("", ""),
        ("READ THIS BEFORE QUOTING ANY NUMBER", ""),
        (
            "The two sources do not mean the same thing by 'launch'.",
            "Nawy flags only what appears on its new-launches page — a curated, "
            "small set. Property Finder flags anything whose construction phase is "
            "pre-launch, launch, under construction or off-plan. That is why one "
            "reports tens and the other hundreds. They are not comparable, and "
            "summing them across sources overstates the market.",
        ),
        (
            "Deduplicated, not summed.",
            "A project both sources list appears once here. The per-source sheet "
            "shows the raw rows, where the same project can appear twice.",
        ),
        (
            "The flag is read through canonical_id.",
            "Usually only one source flags a given project. When the other source "
            "wins canonical, the flag sits on the duplicate row. Filtering "
            "is_launch AND canonical_id IS NULL finds 594; resolving through "
            "canonical finds 952.",
        ),
        (
            "Entry price, not average price.",
            "min_price is the cheapest listed unit, in EGP. Blank means the source "
            "publishes no price — about 41% of the catalogue. Blank is not zero.",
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
    args = parser.parse_args()

    with session_scope() as session:
        deduped = session.execute(DEDUPED)
        deduped_headers = list(deduped.keys())
        deduped_rows = deduped.all()

        per_source = session.execute(PER_SOURCE)
        per_source_headers = list(per_source.keys())
        per_source_rows = per_source.all()

    book = Workbook()
    _notes(book.active, len(deduped_rows), per_source_rows)
    book.active.title = "Read me"
    _write(book.create_sheet("Launches"), deduped_rows, deduped_headers)
    _write(book.create_sheet("By source (raw)"), per_source_rows, per_source_headers)

    out = Path(args.out)
    book.save(out)
    print(f"{out}  —  {len(deduped_rows)} unique launches, {len(per_source_rows)} source rows")


if __name__ == "__main__":
    main()
