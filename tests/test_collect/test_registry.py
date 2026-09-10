import pytest

from collect.registry import COLLECTOR_REGISTRY, get_collector_class
from collect.scraper_db import (
    NawyScraperDbCollector,
    PropertyFinderScraperDbCollector,
)


def test_known_sources_resolve():
    assert get_collector_class("nawy") is NawyScraperDbCollector
    assert get_collector_class("property_finder") is PropertyFinderScraperDbCollector


def test_unknown_source_names_the_known_ones():
    """A typo in a schedule must not surface as a bare KeyError at 3am."""
    with pytest.raises(ValueError) as exc:
        get_collector_class("nawi")

    assert "nawi" in str(exc.value)
    assert "nawy" in str(exc.value)


def test_every_registered_collector_declares_its_contract():
    """The registry key and the collector's own name must agree, or a scheduled
    run collects one source under another's floor."""
    for name, collector in COLLECTOR_REGISTRY.items():
        assert collector.name == name
        assert collector.min_projects > 0


def test_source_names_survived_the_move_to_the_scraper_database():
    """The scraper files Property Finder under `propertyfinder`; we file it
    under `property_finder`. Adopting its spelling would orphan every row
    already in the catalogue and reset the dedup ordering."""
    assert NawyScraperDbCollector.scraper_source == "nawy"
    assert PropertyFinderScraperDbCollector.scraper_source == "propertyfinder"
