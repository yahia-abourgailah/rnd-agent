"""Collecting from the scraper project's database instead of the portals.

Every fixture here is a verbatim row from `tai_ai_db`, captured once, so the
tests describe the data as it actually arrives — including the two Nawy payload
shapes and the price-of-nothing rows an unlaunched compound produces.
"""

import json
import pathlib
from datetime import UTC, datetime, timedelta

import pytest

from collect.scraper_db import (
    STALE_AFTER_DAYS,
    NawyScraperDbCollector,
    ProjectFacts,
    PropertyFinderScraperDbCollector,
    facts_from_units,
    is_listing_shaped,
    map_nawy_developer,
    map_nawy_project,
    map_nawy_unit,
)
from models import SaleType

FIXTURES = pathlib.Path(__file__).resolve().parents[1] / "fixtures" / "scraper_db"


def load(name: str) -> list[dict]:
    return json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))


class FakeScraperDb:
    """The fixture rows, served the way ScraperDb serves the real ones."""

    def __init__(self, projects=None, units=None, developers=None, last_updated=None):
        self._last_updated = last_updated or datetime.now(UTC)
        self._projects = projects if projects is not None else load("nawy_projects")
        self._units = units if units is not None else load("nawy_units")
        self._developers = (
            developers if developers is not None else load("nawy_developers")
        )

    def projects(self, source, limit=None):
        return self._projects[:limit] if limit else self._projects

    def units(self, source):
        return self._units

    def developers(self, source):
        return self._developers

    def last_updated(self, source):
        return self._last_updated


@pytest.fixture
def project_rows():
    return load("nawy_projects")


@pytest.fixture
def rows_by_id(project_rows):
    return {row["source_id"]: row for row in project_rows}


# --------------------------------------------------------------------------- #
# The two Nawy payload shapes
# --------------------------------------------------------------------------- #
def test_the_fixture_holds_both_nawy_shapes(project_rows):
    """Guards the fixture itself: a capture that lost one shape would leave
    half the catalogue's mapping untested."""
    shapes = {is_listing_shaped(row["raw"]) for row in project_rows}

    assert shapes == {True, False}


def test_a_listing_shaped_row_is_named_after_its_project_not_its_advert(rows_by_id):
    """`raw.name` on a listing-shaped row is the advert headline — "Chalet Roof
    for sale in Maison Solare with 3 bedrooms by Misr Italia Properties". Using
    it would fill the catalogue with sentences instead of project names."""
    row = rows_by_id["1005"]
    assert is_listing_shaped(row["raw"])

    project = map_nawy_project(row)

    assert project.name == "Dijar"
    assert "for sale" not in project.name


def test_the_compound_id_is_the_identity_on_both_shapes(project_rows):
    """The scraper keyed every row on the compound, whichever payload it
    captured. Keying on the listing id instead would split one project into
    many and break every link already in the catalogue."""
    for row in project_rows:
        project = map_nawy_project(row)

        assert project.source_id == row["source_id"]


def test_a_compound_shaped_row_still_yields_a_usable_project(rows_by_id):
    """Roughly a third of Nawy arrives with identity only. Those projects must
    still land — with nulls, not with invented figures."""
    row = rows_by_id["1000"]
    assert not is_listing_shaped(row["raw"])

    project = map_nawy_project(row)

    assert project.name == "Obsidier"
    assert project.developer_source_id and project.area_source_id
    assert project.min_price is None
    assert project.delivery_date is None


# --------------------------------------------------------------------------- #
# Price
# --------------------------------------------------------------------------- #
def test_the_projects_own_units_outrank_the_listing_price(rows_by_id):
    """A listing-shaped row's price is one asking price. Dijar's cheapest unit
    is 3.7m against a listing price of 4.7m, and the project's price is what
    the cheapest unit costs."""
    row = rows_by_id["1005"]
    facts = facts_from_units([u for u in map(map_nawy_unit, load("nawy_units")) if u])

    project = map_nawy_project(row, facts["1005"])

    assert row["raw"]["min_price"] == 4700000
    assert project.min_price == 3700000


def test_the_listing_price_is_used_when_there_are_no_units(rows_by_id):
    project = map_nawy_project(rows_by_id["10"], ProjectFacts())

    assert project.min_price == rows_by_id["10"]["raw"]["min_price"]


def test_an_unpublished_price_is_null_not_zero(rows_by_id):
    """Nawy sends 0 for a price it has not published — every primary unit of an
    unlaunched compound looks like this. Stored as 0 it reads as free and sorts
    to the top of any cheapest-first view."""
    units = [u for u in map(map_nawy_unit, load("nawy_units")) if u]
    facts = facts_from_units(units)

    project = map_nawy_project(rows_by_id["1198"], facts.get("1198"))

    assert rows_by_id["1198"]["raw"]["min_price"] == 0
    assert project.min_price is None


# --------------------------------------------------------------------------- #
# Payment terms
# --------------------------------------------------------------------------- #
def test_the_down_payment_is_computed_as_a_share_of_the_price(rows_by_id):
    """Nawy publishes an amount where the catalogue holds a percentage."""
    row = rows_by_id["1005"]
    raw = row["raw"]

    project = map_nawy_project(row)

    expected = round(raw["min_down_payment"] / raw["min_price"] * 100, 2)
    assert project.down_payment_pct == expected
    assert 0 <= project.down_payment_pct <= 100


def test_the_down_payment_share_ignores_the_rolled_up_project_price(rows_by_id):
    """Both figures describe one listing. Dividing the listing's down payment
    by the project's cheapest unit would report a share nobody was quoted."""
    row = rows_by_id["1005"]
    facts = ProjectFacts(min_price=1.0)

    assert map_nawy_project(row, facts).down_payment_pct == (
        map_nawy_project(row).down_payment_pct
    )


def test_instalment_figures_are_read_from_the_record(rows_by_id):
    row = rows_by_id["1005"]

    project = map_nawy_project(row)

    assert project.installment_years == row["raw"]["max_installment_years"]
    assert project.monthly_installment == row["raw"]["min_installments"]


# --------------------------------------------------------------------------- #
# Units
# --------------------------------------------------------------------------- #
def test_resale_units_never_reach_the_catalogue():
    """More than half of what the scraper holds is resale, which is a different
    market from the primary stock this product tracks."""
    rows = load("nawy_units")
    assert any(row["resale"] for row in rows)

    units = [u for u in map(map_nawy_unit, rows) if u]

    assert units
    assert all(unit.sale_type is SaleType.PRIMARY for unit in units)
    assert len(units) == sum(1 for row in rows if not row["resale"])


def test_a_unit_is_mapped_from_the_scrapers_columns():
    row = next(
        r for r in load("nawy_units") if not r["resale"] and float(r["starting_price"])
    )

    unit = map_nawy_unit(row)

    assert unit.price == float(row["starting_price"])
    assert unit.unit_area_sqm == float(row["area_from"])
    assert unit.bathrooms == row["bathrooms_from"]
    assert unit.ready_by == str(row["delivery_date"])[:10]
    assert unit.property_type == row["property_type"].lower()


def test_a_units_zero_price_and_area_become_null():
    row = next(r for r in load("nawy_units") if not r["resale"] and not float(r["starting_price"]))

    unit = map_nawy_unit(row)

    assert unit.price is None
    assert unit.unit_area_sqm is None


def test_units_supply_the_property_mix_a_listing_cannot():
    """A listing-shaped row names one property type. The project sells several,
    and the property-mix report reads the project."""
    units = [u for u in map(map_nawy_unit, load("nawy_units")) if u]

    facts = facts_from_units(units)

    assert len(facts["1198"].property_types) > 1


# --------------------------------------------------------------------------- #
# Developers and areas
# --------------------------------------------------------------------------- #
def test_a_developer_is_read_from_the_columns_not_the_payload():
    """A third of the scraper's developer rows carry a listing payload in `raw`
    that describes a property rather than the company."""
    row = next(r for r in load("nawy_developers") if r["name_en"])

    developer = map_nawy_developer(row)

    assert developer.name == row["name_en"]
    assert developer.source_id == row["source_id"]


def test_areas_keep_nawys_own_ids():
    """The scraper keeps no area table, but every payload carries Nawy's area
    id — the same id space the crawler used, so areas already in the catalogue
    are updated rather than duplicated."""
    row = load("nawy_projects")[0]

    project = map_nawy_project(row)

    assert project.area_source_id == str(row["raw"]["area"]["id"])


# --------------------------------------------------------------------------- #
# Collectors
# --------------------------------------------------------------------------- #
async def test_nawy_collects_every_entity():
    collector = NawyScraperDbCollector(db=FakeScraperDb())

    result = await collector.collect()

    assert result.source == "nawy"
    assert result.counts()["projects"] == len(load("nawy_projects"))
    assert result.developers and result.areas and result.units


async def test_every_project_resolves_to_a_developer_the_run_also_collected():
    """A project pointing at a developer nobody loaded is an orphaned foreign
    key, which is how a run ends up with thousands of unlinked projects."""
    collector = NawyScraperDbCollector(db=FakeScraperDb())

    result = await collector.collect()

    collected = {developer.source_id for developer in result.developers}
    referenced = {p.developer_source_id for p in result.projects if p.developer_source_id}
    assert referenced <= collected


async def test_a_developer_the_developers_table_omits_is_still_created():
    """Gap-fill: the project names the developer even when the developers table
    does not list it."""
    collector = NawyScraperDbCollector(db=FakeScraperDb(developers=[]))

    result = await collector.collect()

    referenced = {p.developer_source_id for p in result.projects if p.developer_source_id}
    assert referenced <= {d.source_id for d in result.developers}


async def test_a_limited_run_drops_units_whose_project_it_did_not_collect():
    """A limited run takes an arbitrary slice of projects. A unit left pointing
    at a project outside that slice has no foreign key to resolve to."""
    collector = NawyScraperDbCollector(limit=1, db=FakeScraperDb())

    result = await collector.collect()

    collected = {project.source_id for project in result.projects}
    assert len(collected) == 1
    assert {unit.project_source_id for unit in result.units} <= collected


async def test_the_launch_flag_comes_from_nawys_own_marker():
    collector = NawyScraperDbCollector(db=FakeScraperDb())

    result = await collector.collect()

    launches = [p.source_id for p in result.projects if p.is_launch]
    assert launches == ["1198"]


async def test_property_finder_derives_developers_and_areas_from_its_projects():
    """Property Finder exposes no standalone developer or area feed, so the
    scraper stores none either."""
    db = FakeScraperDb(projects=load("property_finder_projects"), units=[], developers=[])
    collector = PropertyFinderScraperDbCollector(db=db)

    result = await collector.collect()

    assert result.source == "property_finder"
    assert result.projects and result.developers and result.areas
    assert result.amenities


async def test_property_finder_contributes_no_units():
    """Its listing carries no per-unit rows; units must be empty, not invented."""
    db = FakeScraperDb(projects=load("property_finder_projects"), units=[], developers=[])

    result = await PropertyFinderScraperDbCollector(db=db).collect()

    assert result.units == []


async def test_completed_developments_are_not_flagged_as_launches():
    """The feed is called new-projects but carries finished developments."""
    rows = load("property_finder_projects")
    db = FakeScraperDb(projects=rows, units=[], developers=[])

    result = await PropertyFinderScraperDbCollector(db=db).collect()

    flagged = {p.source_id for p in result.projects if p.is_launch}
    expected = {
        row["source_id"]
        for row in rows
        if row["raw"]["constructionPhase"] == "not_started"
    }
    assert flagged == expected


async def test_collected_projects_are_already_cleaned():
    """Cleaning belongs at the source boundary, so nothing downstream repeats it."""
    result = await NawyScraperDbCollector(db=FakeScraperDb()).collect()

    for project in result.projects:
        assert project.name == project.name.strip()
        if project.delivery_date is not None:
            assert len(project.delivery_date) == 4
        for property_type in project.property_types:
            assert property_type == property_type.lower()


async def test_a_stale_upstream_is_reported_loudly(caplog):
    """Our freshness is now somebody else's schedule. If their catalogue stops
    being refreshed the row count does not move and every floor still passes,
    so the run has to say so itself."""
    stale = datetime.now(UTC) - timedelta(days=STALE_AFTER_DAYS + 1)
    collector = NawyScraperDbCollector(db=FakeScraperDb(last_updated=stale))

    with caplog.at_level("WARNING", logger="collect.scraper_db"):
        await collector.collect()

    assert any("last_updated" in record.message for record in caplog.records)


async def test_a_fresh_upstream_does_not_warn(caplog):
    collector = NawyScraperDbCollector(db=FakeScraperDb())

    with caplog.at_level("WARNING", logger="collect.scraper_db"):
        await collector.collect()

    assert caplog.records == []
