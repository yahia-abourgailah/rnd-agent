"""One Prefect deployment per source, plus the dedup pass that must follow them.

Cadence follows how often the data upstream actually changes, not how cheap it
is to read. Both sources are now read from the scraper project's database in
seconds, so cost stopped being the constraint — but that database is refreshed
in occasional batches (2026-07-16, 08-20, 09-06, 09-09), not continuously.
Collecting four times a day from something that changes every few weeks adds no
freshness and writes ~120 identical availability snapshots per project between
real changes, which is noise in the one table whose history cannot be rebuilt.

Daily is the floor worth keeping: a snapshot a day is the resolution the
availability history is read at, and it picks up a batch within a day of it
landing.

Dedup is scheduled rather than chained because the sources run on different
cadences and must not block one another. It sits after the last daily source of
the day, and is safe to run at any time — it recomputes canonical links from
scratch, so an extra run is a no-op rather than a corruption.
"""

from collect.registry import COLLECTOR_REGISTRY

#: Every cron below is read in this timezone. Stated explicitly because the
#: ordering between sources and dedup is the point, and a server running UTC
#: would shift the 05:00 dedup two or three hours into the collection window
#: depending on the season.
TIMEZONE = "Africa/Cairo"

#: cron, in TIMEZONE. Hour matters: dedup must come after the daily sources,
#: because a source run leaves newly-collected projects unlinked until it runs.
SCHEDULES: dict[str, str] = {
    "nawy": "0 2 * * *",
    "property_finder": "0 3 * * *",
}

DEDUP_DEPLOYMENT: dict = {
    "name": "dedup-catalogue",
    "flow": "dedup-catalogue",
    "parameters": {},
    "cron": "0 5 * * *",
}


def deployment_specs() -> list[dict]:
    """Every deployment this project expects to exist.

    Returned as data rather than registered here so it can be asserted in tests
    and applied by whatever runs Prefect, without importing a server.
    """
    specs = [
        {
            "name": f"collect-{name}",
            "flow": "collect-one-source",
            "parameters": {"source_name": name},
            "cron": SCHEDULES[name],
        }
        for name in sorted(COLLECTOR_REGISTRY)
    ]
    specs.append(DEDUP_DEPLOYMENT)
    return specs
