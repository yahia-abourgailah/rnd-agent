"""Schedules are configuration, but a missing or mis-ordered one fails silently:
the API keeps answering, with stale or un-deduplicated numbers."""

from collect.registry import COLLECTOR_REGISTRY
from pipeline.deployments import DEDUP_DEPLOYMENT, SCHEDULES, deployment_specs


def test_every_registered_source_has_a_schedule():
    """A source that collects but is never scheduled looks healthy and serves
    stale data forever."""
    assert set(SCHEDULES) == set(COLLECTOR_REGISTRY)


def test_each_source_gets_its_own_deployment():
    """One deployment per source is what stops a failing source blocking the
    others."""
    specs = deployment_specs()
    source_specs = [s for s in specs if s["parameters"].get("source_name")]

    assert len(source_specs) == len(COLLECTOR_REGISTRY)
    assert len({s["name"] for s in specs}) == len(specs)


def test_dedup_is_scheduled_too():
    """Existing links now survive collection (upsert_projects resolves through
    canonical), but new duplicates only appear when dedup runs. Unscheduled, a
    newly collected duplicate is never linked to anything."""
    names = {spec["name"] for spec in deployment_specs()}

    assert DEDUP_DEPLOYMENT["name"] in names


def test_dedup_runs_after_any_daily_source():
    """So the day's new rows are linked the same day rather than waiting for the
    next run."""
    dedup_hour = _hour(DEDUP_DEPLOYMENT["cron"])
    daily = {name: cron for name, cron in SCHEDULES.items() if _is_daily(cron)}

    assert daily, "every source is daily; this must not become vacuous"
    for name, cron in daily.items():
        assert _hour(cron) < dedup_hour, name


def test_no_source_is_collected_more_than_once_a_day():
    """Both sources are read from the scraper's database, which is refreshed in
    occasional batches rather than continuously. Polling faster than it changes
    buys no freshness and writes a duplicate availability snapshot per project
    per run — noise in the one table whose history cannot be rebuilt."""
    for name, cron in SCHEDULES.items():
        assert _is_daily(cron), name


def _hour(cron: str) -> int:
    return int(cron.split()[1])


def _is_daily(cron: str) -> bool:
    return "*/" not in cron.split()[1]


def test_every_spec_names_a_flow_the_scheduler_can_serve():
    """A spec naming a flow the server does not know would otherwise surface as
    a crash at start-up on the server, or worse, a schedule that silently never
    fires."""
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "scripts"))
    from serve_flows import FLOWS

    for spec in deployment_specs():
        assert spec["flow"] in FLOWS, spec["name"]


def test_the_timezone_is_stated_rather_than_inherited():
    """The ordering between collection and dedup is the point of these crons; a
    server defaulting to UTC would shift the dedup hour into the collection
    window."""
    from pipeline.deployments import TIMEZONE

    assert TIMEZONE == "Africa/Cairo"
