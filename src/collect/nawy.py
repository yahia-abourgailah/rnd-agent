"""Backfill client for Nawy's public listing API.

Unlike the watch/ adapters (which carve pages into launch candidates for the
LLM), this module reads Nawy's *structured* entity endpoints directly and maps
them onto our relational contract models. No LLM involved — the data is already
structured, so we copy it as-is.

Endpoints (undocumented, public):
    /v1/developers          -> Developer   (paginated, NO total field)
    /v1/areas               -> Area        (paginated, has total)
    /v1/search/compounds    -> Project     (paginated, has total, ~1830)
    /v1/search/properties   -> Unit        (per-compound, has total)

Mapping fails safe: if a payload's shape changes, a record is skipped rather
than crashing the whole backfill. Fetching the launch id set is the deliberate
exception — see fetch_launch_compound_ids.
"""

import json
import logging
from collections import defaultdict
from datetime import UTC, datetime

from collect.base import CollectionResult, merge_by_source_id
from collect.field_map import PaymentTermsMap, read_terms
from models import (
    Area,
    Availability,
    Developer,
    Project,
    SaleType,
    Unit,
    canonical_property_type,
    delivery_year,
    normalize_property_types,
)
from watch.adapters.nawy import (
    UNIT_AREA,
    UNIT_PRICE,
    UNIT_READY_BY,
    UNIT_TYPE,
    NawyAdapter,
    fetch_primary_units,
    is_primary,
)
from watch.fetcher import Fetcher

logger = logging.getLogger(__name__)

SOURCE = "nawy"

_DEVELOPERS_API = "https://listing-api.nawy.com/v1/developers"
_AREAS_API = "https://listing-api.nawy.com/v1/areas"
_COMPOUNDS_API = "https://listing-api.nawy.com/v1/search/compounds"
_NEW_LAUNCHES_URL = "https://www.nawy.com/new-launches"

#: Where Nawy publishes each payment figure on a compound record. It states no
#: monthly instalment at compound level, so that path stays unset.
PAYMENT_TERMS = PaymentTermsMap(
    down_payment_pct="developerPlan.downPaymentPercentage",
    installment_years="developerPlan.numberOfInstallmentYears",
)

_PAGE_SIZE = 50  # entity endpoints accept up to 50; larger is rejected
_MAX_ENTITY_PAGES = 200  # safety stop for the total-less developers endpoint


# --------------------------------------------------------------------------- #
# Fetching (paginated)
# --------------------------------------------------------------------------- #
async def _fetch_all_pages(
    fetcher: Fetcher, url: str, limit: int | None = None
) -> list[dict]:
    """Walk a paginated `{results: [...]}` endpoint until it runs dry.

    Stops on the FIRST empty page rather than trusting a requested pageSize —
    the developers endpoint reports no `total` and may cap page size, so
    "empty results" is the only reliable end signal.
    """
    collected: list[dict] = []
    for page_number in range(1, _MAX_ENTITY_PAGES + 1):
        params = [("page", page_number), ("pageSize", _PAGE_SIZE)]
        response = await fetcher.fetch_json(url, params=params)
        try:
            body = json.loads(response.content)
        except json.JSONDecodeError:
            logger.warning("Non-JSON response from %s page %s", url, page_number)
            break
        results = body.get("results") or []
        if not results:
            break
        collected.extend(results)
        if limit is not None and len(collected) >= limit:
            return collected[:limit]
        total = body.get("total")
        if total is not None and len(collected) >= total:
            break
    return collected


async def fetch_developers(fetcher: Fetcher, limit: int | None = None) -> list[dict]:
    return await _fetch_all_pages(fetcher, _DEVELOPERS_API, limit)


async def fetch_areas(fetcher: Fetcher, limit: int | None = None) -> list[dict]:
    return await _fetch_all_pages(fetcher, _AREAS_API, limit)


async def fetch_compounds(fetcher: Fetcher, limit: int | None = None) -> list[dict]:
    return await _fetch_all_pages(fetcher, _COMPOUNDS_API, limit)


async def fetch_launch_compound_ids(fetcher: Fetcher) -> set[int]:
    """The compound ids currently featured on Nawy's new-launches page.

    Reuses the proven NawyAdapter parser rather than inventing a second way to
    identify launches.

    Raises rather than returning an empty set on failure: every compound is
    flagged against this set, so "nothing came back" would silently clear
    is_launch on every project and quietly empty the launch reports.
    """
    try:
        page = await fetcher.fetch_rendered_html(_NEW_LAUNCHES_URL)
    except Exception as exc:
        raise RuntimeError(
            "Could not fetch Nawy's new-launches page; refusing to backfill with "
            "an empty launch set, which would clear is_launch on every project."
        ) from exc
    records = NawyAdapter.extract_launch_records(page.content)
    launch_ids = {r["compound_id"] for r in records if r.get("compound_id") is not None}
    if not launch_ids:
        raise RuntimeError(
            "Nawy's new-launches page yielded no compound ids — its markup has "
            "likely changed. Refusing to clear is_launch on every project."
        )
    return launch_ids


# --------------------------------------------------------------------------- #
# Mapping (pure — unit-testable without network)
# --------------------------------------------------------------------------- #
def _date_from_unit_readyby(ready_by) -> str | None:
    """Unit records report readyBy as an ISO datetime ("2030-07-06T...")."""
    if not ready_by:
        return None
    return str(ready_by)[:10]


def map_developer(raw: dict) -> Developer | None:
    if raw.get("id") is None or not raw.get("name"):
        return None
    return Developer(
        source=SOURCE,
        source_id=str(raw["id"]),
        name=raw["name"],
        slug=raw.get("slug"),
        logo_url=raw.get("image"),
        projects_count=raw.get("compoundsCount"),
        raw=raw,
    )


def map_area(raw: dict) -> Area | None:
    if raw.get("id") is None or not raw.get("name"):
        return None
    return Area(
        source=SOURCE,
        source_id=str(raw["id"]),
        name=raw["name"],
        slug=raw.get("slug"),
        city=raw.get("parentAreaName"),
        raw=raw,
    )


def _plan_field(raw: dict, field: str):
    """Read one plan field, preferring the developer plan.

    Falls back per field rather than picking a whole plan: Nawy routinely sends
    a developerPlan carrying a price but a null readyBy while the resalePlan
    carries the delivery date, so choosing one dict wholesale drops real data.

    Only safe for facts that belong to the building rather than to the sale.
    Delivery date qualifies; price does not, which is why min_price reads the
    developer plan directly — a resale price is not the project's asking price.
    """
    for plan_key in ("developerPlan", "resalePlan"):
        value = (raw.get(plan_key) or {}).get(field)
        if value:
            return value
    return None


def _payment_terms(raw: dict):
    """The compound's published terms, logging any figure that could not be read."""
    terms, problems = read_terms(raw, PAYMENT_TERMS)
    for problem in problems:
        logger.warning(
            "%s compound %s: %s at %s is unusable (%s)",
            SOURCE,
            raw.get("id"),
            problem.field,
            problem.path,
            problem.reason,
        )
    return terms


def map_compound(raw: dict, launch_ids: set[int]) -> Project | None:
    if raw.get("id") is None or not raw.get("name"):
        return None
    property_types = normalize_property_types(
        pt["name"] for pt in (raw.get("propertyTypes") or []) if pt.get("name")
    )
    terms = _payment_terms(raw)
    return Project(
        source=SOURCE,
        source_id=str(raw["id"]),
        name=raw["name"],
        slug=raw.get("slug"),
        developer_source_id=str(raw["developerId"]) if raw.get("developerId") else None,
        area_source_id=str(raw["areaId"]) if raw.get("areaId") else None,
        min_price=(raw.get("developerPlan") or {}).get("minPrice") or None,
        currency=(raw.get("developerPlan") or {}).get("currency"),
        property_types=property_types,
        is_launch=raw.get("id") in launch_ids,
        delivery_date=delivery_year(_plan_field(raw, "readyBy")),
        down_payment_pct=terms.down_payment_pct,
        installment_years=terms.installment_years,
        monthly_installment=terms.monthly_installment,
        image_url=raw.get("imageUrl"),
        description=raw.get("subtitle"),
        raw=raw,
    )


def map_unit(raw: dict) -> Unit | None:
    """Map one web-API unit record.

    Returns None for resale units as well as unidentifiable ones: this product
    tracks primary and off-plan stock, and the mapper is the last place a resale
    record can be stopped before it reaches the catalogue.

    Nawy sends 0 for a price or area it has not published — common on unlaunched
    compounds. Those become NULL rather than a literal zero, which would read as
    "free" or "no space" and sort to the top of any cheapest-first view.
    """
    if raw.get("id") is None or not is_primary(raw):
        return None
    compound = raw.get("compound") or {}
    return Unit(
        source=SOURCE,
        source_id=str(raw["id"]),
        project_source_id=str(compound["id"]) if compound.get("id") else None,
        property_type=canonical_property_type((raw.get(UNIT_TYPE) or {}).get("name")),
        unit_area_sqm=raw.get(UNIT_AREA) or None,
        bedrooms=raw.get("number_of_bedrooms"),
        bathrooms=raw.get("number_of_bathrooms"),
        price=raw.get(UNIT_PRICE) or None,
        currency=raw.get("currency"),
        ready_by=_date_from_unit_readyby(raw.get(UNIT_READY_BY)),
        finishing=raw.get("finishing"),
        sale_type=SaleType.PRIMARY,
        raw=raw,
    )


def developers_from_compounds(compounds: list[dict]) -> list[Developer]:
    """Minimal developer rows for developerIds that appear on compounds but were
    not returned by /v1/developers — so every project's FK resolves."""
    seen: dict[str, Developer] = {}
    for raw in compounds:
        dev_id = raw.get("developerId")
        if dev_id is None:
            continue
        key = str(dev_id)
        if key not in seen:
            seen[key] = Developer(
                source=SOURCE,
                source_id=key,
                name=raw.get("developerName") or f"developer {key}",
                logo_url=raw.get("developerLogoUrl"),
            )
    return list(seen.values())


def compute_availability(units: list[Unit], snapshot_at: datetime) -> list[Availability]:
    """Roll units up to one availability snapshot per project.

    Nawy has no availability endpoint — this summary is derived from the unit
    rows we already hold. available_units == total_units because every unit Nawy
    returns is a currently-listed (available) unit.
    """
    grouped: dict[str, list[Unit]] = defaultdict(list)
    for unit in units:
        if unit.project_source_id:
            grouped[unit.project_source_id].append(unit)

    snapshots: list[Availability] = []
    for project_source_id, group in grouped.items():
        prices = [u.price for u in group if u.price]
        per_sqm = [
            u.price / u.unit_area_sqm for u in group if u.price and u.unit_area_sqm
        ]
        unit_types = sorted({u.property_type for u in group if u.property_type})
        years = sorted({u.ready_by[:4] for u in group if u.ready_by})
        delivery_range = None
        if years:
            delivery_range = years[0] if len(years) == 1 else f"{years[0]}-{years[-1]}"

        snapshots.append(
            Availability(
                source=group[0].source,
                project_source_id=project_source_id,
                snapshot_at=snapshot_at,
                total_units=len(group),
                available_units=len(group),
                min_price=min(prices) if prices else None,
                max_price=max(prices) if prices else None,
                price_per_sqm_min=round(min(per_sqm), 2) if per_sqm else None,
                price_per_sqm_max=round(max(per_sqm), 2) if per_sqm else None,
                unit_types=unit_types,
                delivery_range=delivery_range,
            )
        )
    return snapshots


def areas_from_compounds(compounds: list[dict]) -> list[Area]:
    """Minimal area rows for areaIds that appear on compounds but were not
    returned by /v1/areas (e.g. leaf areas under a parent)."""
    seen: dict[str, Area] = {}
    for raw in compounds:
        area_id = raw.get("areaId")
        if area_id is None:
            continue
        key = str(area_id)
        if key not in seen:
            seen[key] = Area(
                source=SOURCE,
                source_id=key,
                name=raw.get("areaName") or f"area {key}",
                city=raw.get("parentAreaName"),
            )
    return list(seen.values())


class NawyCollector:
    """Nawy: developers, areas and compounds from the entity endpoints, plus
    primary units from the web API.

    `units_scope="launches"` fetches units only for compounds on the
    new-launches page — one request each. `"all"` takes one catalogue-wide scan
    instead, which is far cheaper than 1,800 per-compound requests.
    """

    name = SOURCE
    min_projects = 1500
    rate_limit_seconds = 3

    def __init__(
        self, fetcher: Fetcher, units_scope: str = "all", limit: int | None = None
    ):
        self.fetcher = fetcher
        self.units_scope = units_scope
        self.limit = limit

    async def collect(self) -> CollectionResult:
        launch_ids = await fetch_launch_compound_ids(self.fetcher)

        developer_raw = await fetch_developers(self.fetcher)
        area_raw = await fetch_areas(self.fetcher)
        compound_raw = await fetch_compounds(self.fetcher, self.limit)

        projects = [p for p in (map_compound(c, launch_ids) for c in compound_raw) if p]
        developers = merge_by_source_id(
            [d for d in (map_developer(d) for d in developer_raw) if d]
            + developers_from_compounds(compound_raw)
        )
        areas = merge_by_source_id(
            [a for a in (map_area(a) for a in area_raw) if a]
            + areas_from_compounds(compound_raw)
        )

        units = [u for u in (map_unit(u) for u in await self._unit_payloads(projects)) if u]

        return CollectionResult(
            source=self.name,
            developers=developers,
            areas=areas,
            projects=projects,
            units=units,
            fetched_at=datetime.now(UTC),
        )

    async def _unit_payloads(self, projects: list[Project]) -> list[dict]:
        loaded = {int(p.source_id) for p in projects}
        if self.units_scope == "all":
            everything = await fetch_primary_units(self.fetcher)
            return [u for u in everything if (u.get("compound") or {}).get("id") in loaded]

        payloads: list[dict] = []
        for project in projects:
            if project.is_launch:
                payloads.extend(
                    await fetch_primary_units(
                        self.fetcher, compound_id=int(project.source_id)
                    )
                )
        return payloads
