"""Source name -> collector class. Adding a source is one line here.

Keyed on each collector's own `name` rather than a literal, so the registry key
and the collector cannot drift apart — a mismatch would run one source under
another's sanity floor.

Both sources are now read from the scraper project's database rather than
crawled (see collect/scraper_db.py). The names are unchanged, because they are
the identity the catalogue, the dedup ordering and the insights API's `source`
parameter are all built on.
"""

from collect.scraper_db import (
    NawyScraperDbCollector,
    PropertyFinderScraperDbCollector,
)

COLLECTOR_REGISTRY: dict[str, type] = {
    NawyScraperDbCollector.name: NawyScraperDbCollector,
    PropertyFinderScraperDbCollector.name: PropertyFinderScraperDbCollector,
}


def get_collector_class(name: str) -> type:
    try:
        return COLLECTOR_REGISTRY[name]
    except KeyError:
        raise ValueError(
            f"No collector registered for {name!r}. "
            f"Known sources: {sorted(COLLECTOR_REGISTRY)}"
        ) from None
