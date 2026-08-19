"""Amenities, promoted out of the raw payload.

Property Finder publishes a fixed vocabulary with stable ids whose names map
one-to-one onto them, so this is a controlled list rather than free text and
nothing needs fuzzy matching. Nawy publishes none at all.
"""

from collect.property_finder import (
    _amenity_entries,
    amenities_from_projects,
    map_project,
)


def _raw(*amenities, **overrides):
    raw = {
        "id": "p-1",
        "title": "Reef Town",
        "amenities": list(amenities),
    }
    raw.update(overrides)
    return raw


def _amenity(id_, name):
    return {"id": id_, "name": name}


def test_the_vocabulary_is_collected_from_the_projects_that_use_it():
    """Property Finder exposes no standalone amenity feed, so the list is
    assembled from usage."""
    raws = [
        _raw(_amenity("a-1", "Gymnasium")),
        _raw(_amenity("a-2", "Infinity Pool")),
    ]

    assert sorted(a.name for a in amenities_from_projects(raws)) == [
        "Gymnasium",
        "Infinity Pool",
    ]


def test_an_amenity_used_by_many_projects_is_listed_once():
    raws = [_raw(_amenity("a-1", "Gymnasium")) for _ in range(3)]

    assert len(amenities_from_projects(raws)) == 1


def test_the_source_id_is_what_deduplicates_not_the_name():
    """The id is the upsert key, so two ids are two amenities even if a source
    ever renamed one."""
    raws = [_raw(_amenity("a-1", "Gym"), _amenity("a-2", "Gym"))]

    assert len(amenities_from_projects(raws)) == 2


def test_an_amenity_missing_an_id_is_skipped():
    """The id is what a later run upserts onto; without it the row would
    duplicate on every collection."""
    assert _amenity_entries(_raw({"name": "Gymnasium"})) == []


def test_an_amenity_missing_a_name_is_skipped():
    assert _amenity_entries(_raw({"id": "a-1"})) == []


def test_a_project_without_amenities_yields_none():
    assert _amenity_entries({"id": "p-1", "title": "X"}) == []


def test_a_malformed_amenities_field_does_not_raise():
    """A shape change upstream must degrade to no amenities, not a failed run."""
    assert _amenity_entries(_raw(**{"amenities": "not a list"})) == []
    assert _amenity_entries(_raw(**{"amenities": None})) == []
    assert _amenity_entries({"amenities": ["just a string"]}) == []


def test_a_mapped_project_carries_its_amenity_ids():
    """The ids, not the names — the db layer resolves them the same way it
    resolves developer_source_id."""
    project = map_project(_raw(_amenity("a-1", "Gymnasium"), _amenity("a-2", "Pool")))

    assert project.amenity_source_ids == ["a-1", "a-2"]


def test_a_project_with_no_amenities_maps_to_an_empty_list():
    project = map_project({"id": "p-1", "title": "X"})

    assert project.amenity_source_ids == []
