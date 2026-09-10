"""One availability snapshot per project per run, for every source.

Sources without unit rows contribute price and delivery only; that is still
enough for price movement and new-entrant detection, and a project with no
snapshot has no history at all. History cannot be backfilled, so a run writes a
snapshot whether or not anything changed — including for projects the source has
stopped listing, which is what `delisted_snapshots` covers.
"""

from collections import defaultdict
from datetime import datetime

from collect.base import CollectionResult
from models import Availability, Unit


def compute_availability(units: list[Unit], snapshot_at: datetime) -> list[Availability]:
    """Roll units up to one availability snapshot per project.

    No source publishes an availability endpoint, so this summary is derived
    from the unit rows we already hold. available_units == total_units because
    every unit a source returns is a currently-listed (available) unit.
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


def snapshots_for(result: CollectionResult) -> list[Availability]:
    """A snapshot for every project the run collected.

    Projects whose units were collected get the full rollup — unit counts,
    price range, price per sqm. The rest get what the project record itself
    knows.
    """
    rollups = {
        snapshot.project_source_id: snapshot
        for snapshot in compute_availability(result.units, result.fetched_at)
    }

    return [
        rollups.get(project.source_id)
        or Availability(
            source=result.source,
            project_source_id=project.source_id,
            snapshot_at=result.fetched_at,
            min_price=project.min_price,
            delivery_range=project.delivery_date,
        )
        for project in result.projects
    ]


def delisted_snapshots(
    previously_listed: set[str], result: CollectionResult
) -> list[Availability]:
    """A closing snapshot for every project the source has stopped listing.

    `previously_listed` holds the source's own project ids that were listed at
    their most recent snapshot, so a project already recorded as delisted is not
    re-recorded on every subsequent run.

    Carries no prices: the point of the row is the absence, and repeating the
    last known price would make a withdrawn project look like a live listing to
    anything reading the latest snapshot.
    """
    collected = {project.source_id for project in result.projects}
    return [
        Availability(
            source=result.source,
            project_source_id=source_id,
            snapshot_at=result.fetched_at,
            is_listed=False,
        )
        for source_id in sorted(previously_listed - collected)
    ]
