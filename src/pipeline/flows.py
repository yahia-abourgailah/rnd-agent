import logging

from prefect import flow

from collect.absence import AbsenceReport, decide
from collect.registry import get_collector_class
from collect.report import RunReport, StopReason, evaluate
from collect.snapshot import delisted_snapshots, snapshots_for
from config.settings import settings
from db import repository as repo
from db.dedup_checks import check_dedup
from dedup import matcher, resolver
from dedup.normalize import normalize_area_name

logger = logging.getLogger(__name__)

#: Per-source minimum share of projects carrying a field. Guards the failure a
#: record count cannot see: the expected number of rows, every field empty.
#: Values sit below what each source actually delivers, measured on a full run.
COVERAGE_FLOORS: dict[str, dict[str, float]] = {
    # Nawy's price now depends on how the scraper captured each row: only the
    # listing-shaped rows carry one, and they are 68.8% of the catalogue. If
    # the scraper stops capturing them, the row count stays at 1,934 while the
    # prices drain away — the exact failure a record count cannot see.
    "nawy": {"name": 0.99, "min_price": 0.5},
    "property_finder": {"name": 0.99, "delivery_date": 0.8, "min_price": 0.8},
}


@flow(name="collect-one-source")
async def collect_source(
    source_name: str, dry_run: bool = False, limit: int | None = None
) -> RunReport:
    """Collect one source and persist it, unless the run fails its floors.

    Returns a report rather than raising: one source failing must leave the
    others untouched, and the reason belongs in the report rather than being
    inferred from whatever ends up in the tables.
    """
    collector_class = get_collector_class(source_name)
    collector = collector_class(limit=limit)

    # Taken before the first write. Taken after, rows the run creates in its
    # own first moments look untouched and are retired by the run that wrote
    # them.
    run_started_at = None if dry_run else repo.catalog_now()

    try:
        result = await collector.collect()
    except Exception as exc:
        logger.exception("collect source=%s stop_reason=fetch_error", source_name)
        return RunReport(
            source_name,
            StopReason.FETCH_ERROR,
            {},
            {},
            f"{type(exc).__name__}: {exc}",
        )

    report = evaluate(
        result, collector_class.min_projects, COVERAGE_FLOORS.get(source_name, {})
    )
    if not report.ok:
        logger.error(
            "collect source=%s stop_reason=%s %s",
            source_name,
            report.stop_reason.value,
            report.message,
        )
        return report

    if dry_run:
        logger.info("collect source=%s dry_run counts=%s", source_name, report.counts)
        return report

    developer_map = repo.upsert_developers(result.developers)
    area_map = repo.upsert_areas(result.areas)
    project_map = repo.upsert_projects(result.projects, developer_map, area_map)
    repo.upsert_units(result.units, project_map)
    amenity_map = repo.upsert_amenities(result.amenities)
    repo.link_project_amenities(result.projects, project_map, amenity_map)

    snapshots = snapshots_for(result)
    # Only a full run can tell absence from "not reached yet". A limited run
    # collects an arbitrary slice, so treating what it missed as delisted would
    # write thousands of false withdrawals.
    if limit is None:
        snapshots += delisted_snapshots(
            repo.listed_project_source_ids(source_name), result
        )
    repo.save_availability(snapshots, project_map)

    # Only a full run can tell absence from "not reached yet", for the same
    # reason the delisted snapshots above are limited to one.
    if limit is None:
        _retire_absent(source_name, run_started_at)

    logger.info(
        "collect source=%s stop_reason=complete counts=%s", source_name, report.counts
    )
    return report


def _retire_absent(source_name: str, run_started_at) -> AbsenceReport:
    """Retire the rows this run did not touch, unless it covered too little.

    Projects and units are decided separately: Property Finder publishes no
    units at all, so one shared verdict would either block its project sweep or
    let a source with no unit coverage retire every unit it has.
    """
    decisions = {}
    retired = {}
    for table in ("projects", "units"):
        coverage = repo.coverage_for(table, source_name, run_started_at)
        decision = decide(coverage, settings.absence_max_shortfall)
        decisions[table] = decision
        if not decision.retire:
            logger.warning(
                "absence sweep skipped source=%s table=%s %s",
                source_name,
                table,
                decision.reason,
            )
            retired[table] = 0
            continue
        retired[table] = repo.retire_absent(table, source_name, run_started_at)

    report = AbsenceReport(
        source=source_name,
        projects=decisions["projects"],
        units=decisions["units"],
        retired_projects=retired["projects"],
        retired_units=retired["units"],
    )
    logger.info(
        "absence sweep source=%s retired_projects=%s retired_units=%s",
        source_name,
        report.retired_projects,
        report.retired_units,
    )
    return report


@flow(name="dedup-catalogue")
def dedup_catalogue(threshold: int = matcher.DEFAULT_THRESHOLD) -> dict:
    """Link the same developer, project and area across sources.

    Runs after collection, never inside it: a source run rewrites
    projects.developer_id from that source's own developer, which undoes the
    remapping onto canonical developers. Collection that is not followed by
    dedup leaves the catalogue counting one company as several, and the API
    keeps answering — with wrong numbers.
    """
    developers = repo.all_developers()
    developer_map = resolver.resolve(
        matcher.cluster_entities(developers, threshold=threshold), developers
    )
    repo.set_developer_canonicals(developer_map)
    repointed = repo.remap_projects_to_canonical_developers()

    projects = repo.all_projects_for_dedup()
    project_map = resolver.resolve(
        matcher.cluster_entities(projects, threshold=threshold, block_key="developer_id"),
        projects,
    )
    repo.set_project_canonicals(project_map)

    areas = repo.all_areas_for_dedup()
    area_map = resolver.resolve(
        matcher.cluster_entities(areas, threshold=threshold, normalizer=normalize_area_name),
        areas,
    )
    repo.set_area_canonicals(area_map)

    merged = {
        "developers_merged": len(developer_map),
        "projects_merged": len(project_map),
        "areas_merged": len(area_map),
        "projects_repointed": repointed,
    }

    # Checked after every dedup, not in CI alone: the invariants are about the
    # live catalogue, and a broken link changes every published number without
    # raising anything.
    violations = check_dedup()
    merged["violations"] = [str(v) for v in violations]
    if violations:
        logger.error(
            "dedup stop_reason=invariant_violation count=%d %s",
            len(violations),
            merged,
        )
    else:
        logger.info("dedup %s", merged)
    return merged
