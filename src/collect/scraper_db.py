"""Collecting the catalogue from the scraper project's database, not the web.

The scraper project already fetches Nawy and Property Finder on its own
schedule and lands them in `realestate.developers/projects/units` in
`tai_ai_db`. Crawling the same two portals ourselves duplicated that work, paid
their rate limits twice and gave the company two answers to the same question,
so the collectors now read those tables instead. They still return the same
contract models the web collectors returned, so dedup, availability, the
insights API and the chatbot cannot tell the difference.

**The normalised columns are not trusted.** On the projects table
`max_price`, `delivery_date`, `amenities` and `payment_plans` are empty on
every row and `starting_price` is filled for Property Finder alone, so the
mapping reads the untouched upstream payload in `raw` and uses columns only
where they are actually populated — developers, units, and a project's name.

Two consequences worth knowing before reading a number that came out of here:

- **Nawy arrives in two payload shapes.** Two thirds of its rows were captured
  from a single listing inside the project (they carry a `compound` object
  naming their parent); the rest are the compound record itself and carry no
  price, no delivery date and no payment terms at all. `source_id` is the
  compound id either way, so the two shapes are two descriptions of one
  project, not two kinds of row — but roughly a third of Nawy projects now
  reach the catalogue with identity only.
- **A listing's price is not the project's price.** Where the project's own
  units are available they are rolled up, which is both a true minimum and the
  same figure the availability snapshot reports. The listing price is the
  fallback, and it is one asking price rather than the cheapest.
"""

import logging
from datetime import UTC, date, datetime

from pydantic import BaseModel, Field
from sqlalchemy import create_engine, text

from collect.base import CollectionResult, merge_by_source_id
from collect.coerce import CoercionError, as_bool, as_number, as_text
from collect.field_map import (
    MAXIMUM_PERCENT,
    MINIMUM_PERCENT,
    PaymentTermsMap,
    read_terms,
)
from collect.property_finder import (
    amenities_from_projects,
    areas_from_projects,
    developers_from_projects,
    map_project as map_property_finder_project,
)
from config.settings import settings
from models import (
    Area,
    Developer,
    Project,
    SaleType,
    Unit,
    canonical_property_type,
    delivery_year,
    normalize_property_types,
)

logger = logging.getLogger(__name__)

#: Where the scraper publishes the catalogue inside `tai_ai_db`.
SCHEMA = "realestate"

#: Our source name -> the value the scraper writes in its `source` column. They
#: differ by an underscore, which is exactly the kind of mismatch that returns
#: zero rows and reads as an empty portal.
SCRAPER_SOURCE = {"nawy": "nawy", "property_finder": "propertyfinder"}

#: Where Nawy states the terms it publishes as figures we can use directly.
#: `min_installments` is the monthly payment, despite the plural. The down
#: payment is absent here because Nawy gives an amount rather than a share —
#: see `_down_payment_pct`.
#: Past this, the scraper's copy of a source is old enough to say so loudly.
#: Sized above its observed refresh gap (batches roughly every two to three
#: weeks) so a normal quiet spell does not cry wolf.
STALE_AFTER_DAYS = 30

NAWY_PAYMENT_TERMS = PaymentTermsMap(
    installment_years="max_installment_years",
    monthly_installment="min_installments",
)

_DEVELOPER_COLUMNS = """
    source_id, name_en, name_ar, official_name, slug,
    description_en, logo_url, project_count, raw
"""
_PROJECT_COLUMNS = """
    source_id, name_en, name_ar, slug, url, description_en,
    area_name, starting_price, currency, status, raw
"""
_UNIT_COLUMNS = """
    u.source_id, p.source_id as project_source_id, u.property_type,
    u.bedrooms, u.bathrooms_from, u.area_from, u.starting_price,
    u.currency, u.delivery_date, u.finishing, u.resale, u.raw
"""


class ScraperDb:
    """Read-only access to the scraper project's catalogue tables.

    Every query filters `deleted_at`: the scraper soft-deletes what a portal
    stops publishing, and reading those rows back would resurrect withdrawn
    projects that our own absence sweep had already retired.
    """

    def __init__(self, url: str | None = None):
        url = url or settings.scraper_db_url
        if not url:
            raise RuntimeError(
                "SCRAPER_DB_URL is unset, so there is nothing to collect from. "
                "Point it at the scraper project's database (tai_ai_db)."
            )
        self._engine = create_engine(url, pool_pre_ping=True)

    def _rows(self, sql: str, **params) -> list[dict]:
        with self._engine.connect() as connection:
            return [dict(row) for row in connection.execute(text(sql), params).mappings()]

    def developers(self, source: str) -> list[dict]:
        return self._rows(
            f"select {_DEVELOPER_COLUMNS} from {SCHEMA}.developers "
            "where source = :source and deleted_at is null order by source_id",
            source=source,
        )

    def projects(self, source: str, limit: int | None = None) -> list[dict]:
        # Ordered so that a limited run takes the same slice every time;
        # an arbitrary slice would make two smoke tests disagree for no reason.
        return self._rows(
            f"select {_PROJECT_COLUMNS} from {SCHEMA}.projects "
            "where source = :source and deleted_at is null "
            "order by source_id" + (f" limit {int(limit)}" if limit else ""),
            source=source,
        )

    def last_updated(self, source: str):
        """When the scraper last touched this source's projects.

        Logged on every run because our freshness is now somebody else's
        schedule. If their catalogue goes stale the row count does not move,
        every floor still passes, and the API keeps serving month-old numbers
        as though they were today's — with nothing in our logs saying so.
        """
        rows = self._rows(
            f"select max(updated_at) as last_updated from {SCHEMA}.projects "
            "where source = :source and deleted_at is null",
            source=source,
        )
        return rows[0]["last_updated"] if rows else None

    def units(self, source: str) -> list[dict]:
        return self._rows(
            f"select {_UNIT_COLUMNS} from {SCHEMA}.units u "
            f"join {SCHEMA}.projects p on p.id = u.project_id "
            "where u.source = :source and u.deleted_at is null "
            "and p.deleted_at is null order by u.source_id",
            source=source,
        )


# --------------------------------------------------------------------------- #
# What a project's own units say about it
# --------------------------------------------------------------------------- #
class ProjectFacts(BaseModel):
    """What a project's units establish, for the fields its record leaves out.

    Read in preference to the project payload rather than as a fallback: a
    listing-shaped Nawy row describes one unit, so its price is an asking price
    for that unit and its property type is that unit's type. The units give the
    cheapest unit and the full type mix, which is what a project record is
    supposed to say.
    """

    min_price: float | None = None
    property_types: list[str] = Field(default_factory=list)
    delivery_date: str | None = None


def facts_from_units(units: list[Unit]) -> dict[str, ProjectFacts]:
    """One ProjectFacts per project, keyed by the source's own project id."""
    grouped: dict[str, list[Unit]] = {}
    for unit in units:
        if unit.project_source_id:
            grouped.setdefault(unit.project_source_id, []).append(unit)

    facts = {}
    for project_source_id, group in grouped.items():
        prices = [unit.price for unit in group if unit.price]
        years = sorted({unit.ready_by[:4] for unit in group if unit.ready_by})
        facts[project_source_id] = ProjectFacts(
            min_price=min(prices) if prices else None,
            property_types=normalize_property_types(
                unit.property_type for unit in group
            ),
            delivery_date=years[0] if years else None,
        )
    return facts


# --------------------------------------------------------------------------- #
# Nawy mapping (pure — unit-testable without a database)
# --------------------------------------------------------------------------- #
def is_listing_shaped(raw: dict) -> bool:
    """Whether this row was captured from a listing inside the project.

    Those rows carry a `compound` object naming their parent, and their
    top-level fields — name, price, area, property type — describe the one
    listing rather than the project.
    """
    return isinstance(raw.get("compound"), dict)


def _down_payment_pct(raw: dict, source_id: str | None) -> float | None:
    """Nawy's down payment as a share of the price, since it publishes an amount.

    Divided by the price on the same record, never by a rolled-up project
    minimum: both figures describe one listing, and mixing them would report a
    share of a price nobody was ever quoted.
    """
    try:
        amount = as_number(raw.get("min_down_payment"))
        price = as_number(raw.get("min_price"))
    except CoercionError as exc:
        logger.warning("nawy project %s: down payment is unusable (%s)", source_id, exc)
        return None
    if not amount or not price:
        return None
    percent = round(amount / price * 100, 2)
    if not MINIMUM_PERCENT <= percent <= MAXIMUM_PERCENT:
        logger.warning(
            "nawy project %s: down payment %s of %s is %s%%, outside %s..%s",
            source_id,
            amount,
            price,
            percent,
            MINIMUM_PERCENT,
            MAXIMUM_PERCENT,
        )
        return None
    return percent


def _nawy_payment_terms(raw: dict, source_id: str | None):
    terms, problems = read_terms(raw, NAWY_PAYMENT_TERMS)
    for problem in problems:
        logger.warning(
            "nawy project %s: %s at %s is unusable (%s)",
            source_id,
            problem.field,
            problem.path,
            problem.reason,
        )
    return terms


def _nawy_name(row: dict, raw: dict) -> str | None:
    """The project's name, never the listing's.

    A listing-shaped row's `raw.name` is the advert headline — "Chalet Roof for
    sale in Maison Solare with 3 bedrooms by Misr Italia Properties" — so it is
    read only when the row is not listing-shaped.
    """
    compound = raw.get("compound") if is_listing_shaped(raw) else None
    return (
        as_text(row.get("name_en"))
        or as_text((compound or {}).get("name"))
        or (None if compound else as_text(raw.get("name")))
    )


def map_nawy_project(row: dict, facts: ProjectFacts | None = None) -> Project | None:
    """One row of the scraper's Nawy projects onto our Project contract."""
    raw = row.get("raw") or {}
    source_id = as_text(row.get("source_id"))
    name = _nawy_name(row, raw)
    if not source_id or not name:
        return None

    facts = facts or ProjectFacts()
    developer = raw.get("developer") or {}
    area = raw.get("area") or {}
    terms = _nawy_payment_terms(raw, source_id)
    subtitle = raw.get("search_subtitle")
    listing_price = as_number(raw.get("min_price")) or None

    return Project(
        source="nawy",
        source_id=source_id,
        name=name,
        # The slug column already holds the compound's slug on both shapes.
        slug=as_text(row.get("slug")) or as_text(raw.get("slug")),
        developer_source_id=str(developer["id"]) if developer.get("id") else None,
        area_source_id=str(area["id"]) if area.get("id") else None,
        min_price=facts.min_price or listing_price,
        currency=as_text(raw.get("currency")) or as_text(row.get("currency")),
        property_types=facts.property_types
        or normalize_property_types([(raw.get("property_type") or {}).get("name")]),
        is_launch=as_bool(raw.get("is_launch_summary")) is True,
        delivery_date=delivery_year(raw.get("min_ready_by")) or facts.delivery_date,
        down_payment_pct=_down_payment_pct(raw, source_id),
        installment_years=terms.installment_years,
        monthly_installment=terms.monthly_installment,
        image_url=as_text(raw.get("image")),
        description=as_text(row.get("description_en"))
        or as_text((subtitle or {}).get("en") if isinstance(subtitle, dict) else None),
        raw=raw,
    )


def map_nawy_developer(row: dict) -> Developer | None:
    """One row of the scraper's Nawy developers onto our Developer contract.

    Reads the columns rather than `raw`: the scraper populated these properly,
    and a third of the rows carry a listing payload in `raw` that describes a
    property rather than the company.
    """
    source_id = as_text(row.get("source_id"))
    name = as_text(row.get("name_en")) or as_text(row.get("official_name"))
    if not source_id or not name:
        return None
    return Developer(
        source="nawy",
        source_id=source_id,
        name=name,
        slug=as_text(row.get("slug")),
        logo_url=as_text(row.get("logo_url")),
        description=as_text(row.get("description_en")),
        projects_count=row.get("project_count"),
        raw=row.get("raw"),
    )


def nawy_developers_from_projects(rows: list[dict]) -> list[Developer]:
    """Minimal developer rows for developers a project names but the developers
    table does not list, so every project's foreign key resolves."""
    seen: dict[str, Developer] = {}
    for row in rows:
        developer = (row.get("raw") or {}).get("developer") or {}
        if developer.get("id") is None:
            continue
        key = str(developer["id"])
        if key not in seen:
            seen[key] = Developer(
                source="nawy",
                source_id=key,
                name=as_text(developer.get("name")) or f"developer {key}",
                slug=as_text(developer.get("slug")),
                logo_url=as_text(developer.get("logo_path")),
            )
    return list(seen.values())


def nawy_areas_from_projects(rows: list[dict]) -> list[Area]:
    """Area rows derived from the area object on each project.

    The scraper keeps no area table, but every Nawy payload carries Nawy's own
    area id and name — the same id space the web collector used, so areas
    already in the catalogue are updated rather than duplicated.
    """
    seen: dict[str, Area] = {}
    for row in rows:
        area = (row.get("raw") or {}).get("area") or {}
        if area.get("id") is None:
            continue
        key = str(area["id"])
        name = as_text(area.get("name")) or as_text(row.get("area_name"))
        if key not in seen and name:
            seen[key] = Area(source="nawy", source_id=key, name=name)
    return list(seen.values())


def _ready_by(value) -> str | None:
    """A unit's delivery date as an ISO day, from a date or an ISO string."""
    if isinstance(value, date):
        return value.isoformat()
    text_value = as_text(value)
    return text_value[:10] if text_value else None


def map_nawy_unit(row: dict) -> Unit | None:
    """One row of the scraper's Nawy units onto our Unit contract.

    Returns None for resale rows: this product tracks primary and off-plan
    stock, and more than half of what the scraper holds is resale.

    Nawy sends 0 for a price or an area it has not published — every primary
    unit of an unlaunched compound looks like this. Those become None rather
    than a literal zero, which would read as "free" or "no space" and sort to
    the top of any cheapest-first view.
    """
    source_id = as_text(row.get("source_id"))
    if not source_id or as_bool(row.get("resale")) is True:
        return None
    return Unit(
        source="nawy",
        source_id=source_id,
        project_source_id=as_text(row.get("project_source_id")),
        property_type=canonical_property_type(as_text(row.get("property_type"))),
        unit_area_sqm=as_number(row.get("area_from")) or None,
        bedrooms=row.get("bedrooms"),
        bathrooms=row.get("bathrooms_from"),
        price=as_number(row.get("starting_price")) or None,
        currency=as_text(row.get("currency")),
        ready_by=_ready_by(row.get("delivery_date")),
        finishing=as_text(row.get("finishing")),
        sale_type=SaleType.PRIMARY,
        raw=row.get("raw"),
    )


# --------------------------------------------------------------------------- #
# Collectors
# --------------------------------------------------------------------------- #
class ScraperDbCollector:
    """Base for a source the scraper project already holds.

    `collect` is declared async to match the collector contract, but the reads
    are ordinary blocking SQL. That is deliberate: this is a batch backfill on
    a schedule, and an async database driver would buy nothing while the work
    is one query per table.
    """

    name: str
    #: The value this source is filed under in the scraper's `source` column.
    scraper_source: str
    min_projects: int

    def __init__(self, limit: int | None = None, db: ScraperDb | None = None):
        self.limit = limit
        self.db = db or ScraperDb()

    async def collect(self) -> CollectionResult:
        raise NotImplementedError

    def _log_upstream_freshness(self) -> None:
        last_updated = self.db.last_updated(self.scraper_source)
        if last_updated is None:
            logger.warning("scraper_db source=%s holds no projects", self.name)
            return
        age_days = (datetime.now(UTC) - last_updated).days
        log = logger.warning if age_days >= STALE_AFTER_DAYS else logger.info
        log(
            "scraper_db source=%s last_updated=%s age_days=%d",
            self.name,
            last_updated.isoformat(),
            age_days,
        )


class NawyScraperDbCollector(ScraperDbCollector):
    """Nawy, as the scraper holds it.

    Units come from the scraper's own units table, which carries far more of
    them than crawling the launches ever did — but resale is more than half of
    it, and only primary stock reaches the catalogue.
    """

    name = "nawy"
    scraper_source = SCRAPER_SOURCE["nawy"]
    min_projects = 1500

    async def collect(self) -> CollectionResult:
        self._log_upstream_freshness()
        project_rows = self.db.projects(self.scraper_source, self.limit)
        collected = {row["source_id"] for row in project_rows}

        units = [
            unit
            for unit in (map_nawy_unit(row) for row in self.db.units(self.scraper_source))
            # A limited run collects an arbitrary slice of projects; a unit
            # whose project was not collected has no foreign key to resolve to.
            if unit and unit.project_source_id in collected
        ]
        facts = facts_from_units(units)

        projects = [
            project
            for project in (
                map_nawy_project(row, facts.get(row["source_id"]))
                for row in project_rows
            )
            if project
        ]

        listed = self.db.developers(self.scraper_source)
        developers = merge_by_source_id(
            [d for d in (map_nawy_developer(row) for row in listed) if d]
            + nawy_developers_from_projects(project_rows)
        )

        return CollectionResult(
            source=self.name,
            developers=developers,
            areas=merge_by_source_id(nawy_areas_from_projects(project_rows)),
            projects=merge_by_source_id(projects),
            units=units,
            fetched_at=datetime.now(UTC),
        )


class PropertyFinderScraperDbCollector(ScraperDbCollector):
    """Property Finder, as the scraper holds it.

    The scraper stores Property Finder's project payload untouched, so this
    reuses the mapping the web collector already used — developers, areas and
    the amenity vocabulary are still derived from the projects, which is all
    Property Finder's listing exposes. It publishes no per-unit rows, so the
    scraper holds none and units stay empty rather than being invented.
    """

    name = "property_finder"
    scraper_source = SCRAPER_SOURCE["property_finder"]
    min_projects = 1000

    async def collect(self) -> CollectionResult:
        self._log_upstream_freshness()
        raws = [
            row["raw"]
            for row in self.db.projects(self.scraper_source, self.limit)
            if isinstance(row.get("raw"), dict)
        ]

        return CollectionResult(
            source=self.name,
            developers=merge_by_source_id(developers_from_projects(raws)),
            areas=merge_by_source_id(areas_from_projects(raws)),
            projects=merge_by_source_id(
                p for p in (map_property_finder_project(raw) for raw in raws) if p
            ),
            units=[],
            amenities=amenities_from_projects(raws),
            fetched_at=datetime.now(UTC),
        )
