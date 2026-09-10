"""Property Finder mapping, against a saved live payload.

This source had no fixture and no test at all — its mapping was written from an
assumed payload shape and never checked against a real one, which is how a feed
containing completed developments came to be flagged entirely as launches.
"""

import json
import pathlib

import pytest

from collect import property_finder as pf

FIXTURE = (
    pathlib.Path(__file__).resolve().parents[1]
    / "fixtures"
    / "live"
    / "property_finder_new_projects.json"
)


@pytest.fixture
def projects():
    return json.loads(FIXTURE.read_text(encoding="utf-8"))["projects"]


def test_completed_developments_are_not_counted_as_launches(projects):
    """The feed is called new-projects but carries finished ones: Mountain View
    Hyde Park has constructionPhase 'completed' and a 2023 delivery."""
    completed = [p for p in projects if p.get("constructionPhase") == "completed"]
    assert completed, "fixture no longer contains a completed project"

    for raw in completed:
        assert pf.map_project(raw).is_launch is False


def test_under_construction_projects_are_not_launches(projects):
    """A project being built is open inventory, not a launch. Flagging the
    whole under_construction set marked 934 of 1,354 Property Finder projects
    as launches — roughly ten times the real figure."""
    building = [p for p in projects if p.get("constructionPhase") == "under_construction"]
    assert building, "fixture no longer contains an under-construction project"

    for raw in building:
        assert pf.map_project(raw).is_launch is False


def test_projects_yet_to_break_ground_are_launches(projects):
    """The closest signal Property Finder offers: construction not started."""
    not_started = [p for p in projects if p.get("constructionPhase") == "not_started"]

    for raw in not_started:
        assert pf.map_project(raw).is_launch is True


def test_a_sold_out_project_is_never_a_launch():
    """salesPhase is null on all but eleven sold-out projects, so the old
    fallback — treating its presence as a launch signal — flagged exactly the
    projects that had finished selling."""
    raw = {"id": "x", "title": "Sold Out Compound", "salesPhase": "sold_out"}

    assert pf.map_project(raw).is_launch is False


def test_not_every_row_is_a_launch(projects):
    flags = [pf.map_project(raw).is_launch for raw in projects]

    assert any(flags) and not all(flags)


def test_slug_is_a_slug_not_a_url_path(projects):
    """shareUrl is '/en/new-projects/palm-hills/palm-hills-phase-5'; every other
    source stores a bare slug in this column."""
    for raw in projects:
        slug = pf.map_project(raw).slug
        if slug is not None:
            assert "/" not in slug


def test_delivery_date_is_a_year_matching_the_other_sources(projects):
    """Property Finder sends full ISO datetimes into a column Nawy fills with a
    year; the delivery-pipeline report had to work around the mismatch."""
    for raw in projects:
        project = pf.map_project(raw)
        if project.delivery_date is not None:
            assert len(project.delivery_date) == 4
            assert project.delivery_date.isdigit()


def test_property_types_are_canonical(projects):
    for raw in projects:
        for property_type in pf.map_project(raw).property_types:
            assert property_type == property_type.lower()
            assert " " not in property_type


def test_an_empty_location_does_not_take_the_whole_run_down(projects):
    """Two projects carry an empty fullName. An empty string is neither a
    description nor None, so passing it through failed validation — and one
    unvalidatable row aborted the collection of all 1,378."""
    raw = dict(projects[0], location={"id": 40817, "fullName": ""})

    project = pf.map_project(raw)

    assert project is not None
    assert project.description is None
    assert project.area_source_id is None


def test_records_missing_an_id_or_title_are_skipped():
    assert pf.map_project({"title": "No id"}) is None
    assert pf.map_project({"id": "abc"}) is None


def test_district_is_taken_at_the_same_granularity_as_nawy_zones(projects):
    location = next(p for p in projects if p.get("location", {}).get("fullName"))["location"]

    district, city = pf._district_and_city(location)

    assert district and city
    assert district != city


def test_down_payment_lands_in_a_column(projects):
    """Property Finder states the figure at the top level, where Nawy nests it."""
    published = next(p for p in projects if p.get("downPaymentPercentage"))

    project = pf.map_project(published)

    assert project.down_payment_pct == float(published["downPaymentPercentage"])


def test_installment_years_stay_unread(projects):
    """`paymentPlans` holds bare unlabelled strings, so reading them as years
    would put a guess on the financing benchmark."""
    with_plans = next((p for p in projects if p.get("paymentPlans")), None)
    assert with_plans is not None

    project = pf.map_project(with_plans)

    assert project.installment_years is None
