import uuid
from datetime import UTC, datetime

from sqlalchemy import delete, func, select, update
from sqlalchemy.dialects.postgresql import insert

from collect.absence import Coverage
from db.engine import session_scope
from db.tables import (
    Amenity as AmenityRow,
    Area as AreaRow,
    Availability as AvailabilityRow,
    Developer as DeveloperRow,
    FetchLog,
    LaunchRow,
    Project as ProjectRow,
    ProjectAmenity as ProjectAmenityRow,
    RawContent,
    Source as SourceRow,
    Unit as UnitRow,
)
from models import (
    Amenity,
    Area,
    Availability,
    ContentType,
    Developer,
    Launch,
    Project,
    RawPage,
    Unit,
)
from watch.change_detector import hash_content


def store_fetch(page: RawPage, source_name: str, content_hash: str, changed: bool) -> None:
    """Persist a fetched payload and log the fetch.

    Called for EVERY fetch, changed or not — an unchanged crawl costs one
    small log row, and the content itself is stored only once per hash.
    """
    with session_scope() as session:
        session.execute(
            insert(RawContent)
            .values(
                content_hash=content_hash,
                content=page.content,
                content_type=page.content_type.value,
                byte_size=len(page.content.encode("utf-8")),
                first_stored_at=datetime.now(UTC),
            )
            .on_conflict_do_nothing(index_elements=["content_hash"])
        )
        session.add(
            FetchLog(
                source_name=source_name,
                url=page.url,
                content_hash=content_hash,
                fetched_at=page.fetched_at,
                changed=changed,
            )
        )


def latest_hash_for(url: str) -> str | None:
    """What change detection compares against — replaces the JSON state file."""
    with session_scope() as session:
        return session.scalar(
            select(FetchLog.content_hash)
            .where(FetchLog.url == url)
            .order_by(FetchLog.fetched_at.desc())
            .limit(1)
        )


def save_launches(launches: list[Launch]) -> int:
    """Persist extracted launches, storing each one's source text once.

    Every launch carries its full raw_content, and a page's worth of launches
    all share the same text — so the payload is upserted by hash and the rows
    reference it. 24 launches from one page cost one raw_content row, not 24
    copies of the same 6KB.
    """
    with session_scope() as session:
        for launch in launches:
            content_hash = hash_content(launch.raw_content)
            session.execute(
                insert(RawContent)
                .values(
                    content_hash=content_hash,
                    content=launch.raw_content,
                    content_type=ContentType.JSON.value
                    if launch.raw_content.lstrip().startswith(("{", "["))
                    else ContentType.HTML.value,
                    byte_size=len(launch.raw_content.encode("utf-8")),
                    first_stored_at=datetime.now(UTC),
                )
                .on_conflict_do_nothing(index_elements=["content_hash"])
            )
            data = launch.model_dump(mode="json", exclude={"raw_content"})
            data["property_types"] = [str(t) for t in data["property_types"]]
            session.add(LaunchRow(**data, raw_content_hash=content_hash))
    return len(launches)


# --------------------------------------------------------------------------- #
# Relational backfill (developers, areas, projects, units, availability).
#
# IDENTITY: every row's `id` is a UUID WE generate. `external_ref` ("nawy:1198")
# is the ORIGIN's identifier, kept only so a re-sync can find a record it already
# stored. Each entity upserts on UNIQUE(external_ref) — re-running syncs in place
# instead of duplicating. Upserts RETURN (id, external_ref) so the caller can
# resolve foreign keys (our UUIDs) for the next stage.
# --------------------------------------------------------------------------- #
_UPSERT_CHUNK = 500


def external_ref(source: str, source_id: str) -> str:
    """The origin's identifier in "source:source_id" form (e.g. "nawy:1198")."""
    return f"{source}:{source_id}"


def source_id_map() -> dict[str, int]:
    """{source name -> registry id}, e.g. {"nawy": 1}. Used to resolve each
    entity's provenance to its sources.id foreign key."""
    with session_scope() as session:
        return dict(session.execute(select(SourceRow.name, SourceRow.id)).all())


def _merge_duplicate_refs(rows: list[dict]) -> list[dict]:
    """Collapse rows sharing an external_ref, keeping every non-null field.

    Postgres refuses to update the same conflict target twice in one statement,
    so duplicates must be collapsed first. The same entity often arrives from
    two endpoints with complementary gaps — an area from /v1/areas carries slug
    and raw but no city, the same area derived from a compound carries city but
    neither — so a later row must not blank a field an earlier one filled.
    """
    merged: dict[str, dict] = {}
    for row in rows:
        row.setdefault("id", uuid.uuid4())
        existing = merged.get(row["external_ref"])
        if existing is None:
            merged[row["external_ref"]] = dict(row)
            continue
        for key, value in row.items():
            if value is not None and key != "id":
                existing[key] = value
    return list(merged.values())


def _upsert_entities(rows: list[dict], table, update_cols: list[str]) -> dict[str, uuid.UUID]:
    """Bulk upsert entity rows; return {external_ref: our generated UUID}.

    Each row is stamped with a fresh UUID for the INSERT case; on conflict the
    existing row keeps its UUID (id is not in update_cols) and RETURNING hands
    back whichever id actually persisted.

    Updates COALESCE against the stored value, so a partial re-sync enriches a
    row and never blanks a field it has no opinion about. Clearing a field is
    therefore not possible through this path — that is deliberate for
    multi-endpoint enrichment, and needs a targeted UPDATE if it is ever wanted.
    """
    if not rows:
        return {}
    unique_rows = _merge_duplicate_refs(rows)

    id_map: dict[str, uuid.UUID] = {}
    with session_scope() as session:
        for start in range(0, len(unique_rows), _UPSERT_CHUNK):
            chunk = unique_rows[start : start + _UPSERT_CHUNK]
            stmt = insert(table).values(chunk)
            updates = {
                c: func.coalesce(stmt.excluded[c], getattr(table, c))
                for c in update_cols
            }
            # A row the source is listing again is live again. Not COALESCEd
            # like the rest: the whole point is to overwrite a retirement, and
            # coalescing against the stored value would preserve it forever.
            if hasattr(table, "deleted_at"):
                updates["deleted_at"] = None
            stmt = stmt.on_conflict_do_update(
                index_elements=["external_ref"],
                set_=updates,
            ).returning(table.id, table.external_ref)
            for row_id, ref in session.execute(stmt).all():
                id_map[ref] = row_id
    return id_map


def upsert_developers(developers: list[Developer]) -> dict[str, uuid.UUID]:
    now = datetime.now(UTC)
    smap = source_id_map()
    rows = [
        {
            "source_id": smap[d.source],
            "external_ref": external_ref(d.source, d.source_id),
            "name": d.name,
            "slug": d.slug,
            "logo_url": d.logo_url,
            "description": d.description,
            "projects_count": d.projects_count,
            "raw": d.raw,
            "first_seen_at": now,
            "last_synced_at": now,
        }
        for d in developers
    ]
    return _upsert_entities(
        rows,
        DeveloperRow,
        ["name", "slug", "logo_url", "description", "projects_count", "raw", "last_synced_at"],
    )


def upsert_areas(areas: list[Area]) -> dict[str, uuid.UUID]:
    now = datetime.now(UTC)
    smap = source_id_map()
    rows = [
        {
            "source_id": smap[a.source],
            "external_ref": external_ref(a.source, a.source_id),
            "name": a.name,
            "slug": a.slug,
            "city": a.city,
            "raw": a.raw,
            "last_synced_at": now,
        }
        for a in areas
    ]
    return _upsert_entities(
        rows, AreaRow, ["name", "slug", "city", "raw", "last_synced_at"]
    )


def through_canonical(entity_id, canonical_by_id: dict):
    """Resolve a duplicate's id onto its canonical row, one hop.

    Applied when writing foreign keys so collection preserves dedup instead of
    reversing it. One hop is deliberate: the matcher's union-find always points
    at a root, and following a chain would hide a bug rather than surface it.
    """
    return canonical_by_id.get(entity_id, entity_id)


def canonical_developer_map() -> dict:
    """{duplicate developer id -> canonical developer id}."""
    with session_scope() as session:
        return dict(
            session.execute(
                select(DeveloperRow.id, DeveloperRow.canonical_id).where(
                    DeveloperRow.canonical_id.isnot(None)
                )
            ).all()
        )


def upsert_projects(
    projects: list[Project],
    dev_map: dict[str, uuid.UUID],
    area_map: dict[str, uuid.UUID],
) -> dict[str, uuid.UUID]:
    now = datetime.now(UTC)
    smap = source_id_map()
    canonical_developers = canonical_developer_map()
    rows = [
        {
            "source_id": smap[p.source],
            "external_ref": external_ref(p.source, p.source_id),
            "name": p.name,
            "slug": p.slug,
            "developer_id": through_canonical(
                dev_map.get(external_ref(p.source, p.developer_source_id)),
                canonical_developers,
            )
            if p.developer_source_id
            else None,
            "area_id": area_map.get(external_ref(p.source, p.area_source_id))
            if p.area_source_id
            else None,
            "min_price": p.min_price,
            "currency": p.currency,
            "property_types": p.property_types,
            "is_launch": p.is_launch,
            "delivery_date": p.delivery_date,
            "down_payment_pct": p.down_payment_pct,
            "installment_years": p.installment_years,
            "monthly_installment": p.monthly_installment,
            "image_url": p.image_url,
            "description": p.description,
            "raw": p.raw,
            "first_seen_at": now,
            "last_synced_at": now,
        }
        for p in projects
    ]
    return _upsert_entities(
        rows,
        ProjectRow,
        [
            "name",
            "slug",
            "developer_id",
            "area_id",
            "min_price",
            "currency",
            "property_types",
            "is_launch",
            "delivery_date",
            "down_payment_pct",
            "installment_years",
            "monthly_installment",
            "image_url",
            "description",
            "raw",
            "last_synced_at",
        ],
    )


def upsert_units(units: list[Unit], project_map: dict[str, uuid.UUID]) -> int:
    now = datetime.now(UTC)
    smap = source_id_map()
    rows = [
        {
            "source_id": smap[u.source],
            "external_ref": external_ref(u.source, u.source_id),
            "project_id": project_map.get(external_ref(u.source, u.project_source_id))
            if u.project_source_id
            else None,
            "property_type": u.property_type,
            "unit_area_sqm": u.unit_area_sqm,
            "bedrooms": u.bedrooms,
            "bathrooms": u.bathrooms,
            "price": u.price,
            "currency": u.currency,
            "ready_by": u.ready_by,
            "finishing": u.finishing,
            "sale_type": u.sale_type.value if u.sale_type else None,
            "raw": u.raw,
            "last_synced_at": now,
        }
        for u in units
    ]
    _upsert_entities(
        rows,
        UnitRow,
        [
            "project_id",
            "property_type",
            "unit_area_sqm",
            "bedrooms",
            "bathrooms",
            "price",
            "currency",
            "ready_by",
            "finishing",
            "sale_type",
            "raw",
            "last_synced_at",
        ],
    )
    return len({r["external_ref"] for r in rows})


def save_availability(
    snapshots: list[Availability], project_map: dict[str, uuid.UUID]
) -> int:
    """Insert availability snapshots (append-only — each is a point in time).

    A run stamps every snapshot with one timestamp, so a retry after a partial
    crash collides with uq_availability_source_project_run and is ignored rather
    than doubling the observation.

    `project_map` covers what the run collected. Delisting snapshots are for
    projects it did not collect, by definition, so anything missing from the map
    is looked up by external_ref instead of being dropped.
    """
    smap = source_id_map()
    saved = 0
    with session_scope() as session:
        for snap in snapshots:
            ref = external_ref(snap.source, snap.project_source_id)
            project_id = project_map.get(ref) or session.scalar(
                select(ProjectRow.id).where(ProjectRow.external_ref == ref)
            )
            if project_id is None:
                continue
            session.execute(
                insert(AvailabilityRow)
                .values(
                    project_id=project_id,
                    source_id=smap[snap.source],
                    snapshot_at=snap.snapshot_at,
                    total_units=snap.total_units,
                    available_units=snap.available_units,
                    min_price=snap.min_price,
                    max_price=snap.max_price,
                    price_per_sqm_min=snap.price_per_sqm_min,
                    price_per_sqm_max=snap.price_per_sqm_max,
                    unit_types=snap.unit_types,
                    delivery_range=snap.delivery_range,
                    is_listed=snap.is_listed,
                )
                .on_conflict_do_nothing(constraint="uq_availability_source_project_run")
            )
            saved += 1
    return saved


def upsert_amenities(amenities: list[Amenity]) -> dict[str, uuid.UUID]:
    """Upsert the amenity vocabulary; return {external_ref: our UUID}."""
    if not amenities:
        return {}
    smap = source_id_map()
    rows = [
        {
            "source_id": smap[a.source],
            "external_ref": external_ref(a.source, a.source_id),
            "name": a.name,
        }
        for a in amenities
    ]
    return _upsert_entities(rows, AmenityRow, ["name"])


def link_project_amenities(
    projects: list[Project],
    project_map: dict[str, uuid.UUID],
    amenity_map: dict[str, uuid.UUID],
) -> int:
    """Replace each project's amenity links with what this run reported.

    Replaced rather than merged: an amenity the source has dropped should
    disappear, and a project's list is small enough that rewriting it is cheaper
    than diffing it.

    Linked to the reporting project, not its canonical — dedup recomputes
    canonical_id every run, so a link written to a canonical target would go
    stale as soon as two projects re-cluster.
    """
    pairs = [
        (project_map[external_ref(p.source, p.source_id)], amenity_map[ref])
        for p in projects
        if external_ref(p.source, p.source_id) in project_map
        for ref in (external_ref(p.source, sid) for sid in p.amenity_source_ids)
        if ref in amenity_map
    ]
    reported = {
        project_map[external_ref(p.source, p.source_id)]
        for p in projects
        if p.amenity_source_ids and external_ref(p.source, p.source_id) in project_map
    }
    if not reported:
        return 0

    with session_scope() as session:
        session.execute(
            delete(ProjectAmenityRow).where(ProjectAmenityRow.project_id.in_(reported))
        )
        if pairs:
            session.execute(
                insert(ProjectAmenityRow)
                .values([{"project_id": pid, "amenity_id": aid} for pid, aid in pairs])
                .on_conflict_do_nothing()
            )
    return len(pairs)


def listed_project_source_ids(source: str) -> set[str]:
    """Source-side ids this source listed at their most recent snapshot.

    Latest-snapshot rather than ever-seen: a project already recorded as
    delisted must not be recorded again on every run afterwards, and one that
    comes back gets a fresh listed snapshot that makes it eligible again.

    Returns the source's own ids, stripped of the "source:" prefix, because that
    is what a CollectionResult carries.
    """
    prefix = f"{source}:"
    latest = (
        select(
            AvailabilityRow.project_id,
            AvailabilityRow.is_listed,
            func.row_number()
            .over(
                partition_by=AvailabilityRow.project_id,
                order_by=AvailabilityRow.snapshot_at.desc(),
            )
            .label("recency"),
        )
        .join(SourceRow, SourceRow.id == AvailabilityRow.source_id)
        .where(SourceRow.name == source)
        .subquery()
    )
    with session_scope() as session:
        refs = session.scalars(
            select(ProjectRow.external_ref)
            .join(latest, latest.c.project_id == ProjectRow.id)
            .where(latest.c.recency == 1, latest.c.is_listed.is_(True))
        ).all()
    return {ref.removeprefix(prefix) for ref in refs}


def all_developers() -> list[dict]:
    """Every developer as a plain dict for the dedup matcher."""
    with session_scope() as session:
        rows = session.execute(
            select(DeveloperRow.id, DeveloperRow.name, DeveloperRow.source_id)
        ).all()
        return [{"id": r.id, "name": r.name, "source_id": r.source_id} for r in rows]


def all_projects_for_dedup() -> list[dict]:
    """Every project with the fields dedup blocks/matches on."""
    with session_scope() as session:
        rows = session.execute(
            select(
                ProjectRow.id,
                ProjectRow.name,
                ProjectRow.source_id,
                ProjectRow.developer_id,
                ProjectRow.area_id,
            )
        ).all()
        return [
            {
                "id": r.id,
                "name": r.name,
                "source_id": r.source_id,
                "developer_id": r.developer_id,
                "area_id": r.area_id,
            }
            for r in rows
        ]


def all_areas_for_dedup() -> list[dict]:
    """Every area with the fields dedup matches on."""
    with session_scope() as session:
        rows = session.execute(
            select(AreaRow.id, AreaRow.name, AreaRow.source_id, AreaRow.city)
        ).all()
        return [
            {"id": r.id, "name": r.name, "source_id": r.source_id, "city": r.city}
            for r in rows
        ]


def set_canonicals(table, mapping: dict) -> int:
    """Write canonical_id for each {duplicate_id -> canonical_id}. Clears
    canonical_id on rows not in the mapping so re-running is idempotent."""
    with session_scope() as session:
        session.execute(update(table).values(canonical_id=None))  # reset
        for dup_id, canonical_id in mapping.items():
            session.execute(
                update(table).where(table.id == dup_id).values(canonical_id=canonical_id)
            )
    return len(mapping)


def set_developer_canonicals(mapping: dict) -> int:
    return set_canonicals(DeveloperRow, mapping)


def set_project_canonicals(mapping: dict) -> int:
    return set_canonicals(ProjectRow, mapping)


def set_area_canonicals(mapping: dict) -> int:
    return set_canonicals(AreaRow, mapping)


def remap_projects_to_canonical_developers() -> int:
    """After developer dedup, repoint projects whose developer is a duplicate to
    the canonical developer — so grouping by developer_id is correct even without
    reading canonical_id everywhere."""
    with session_scope() as session:
        dup = session.execute(
            select(DeveloperRow.id, DeveloperRow.canonical_id).where(
                DeveloperRow.canonical_id.isnot(None)
            )
        ).all()
        n = 0
        for dev_id, canonical_id in dup:
            result = session.execute(
                update(ProjectRow)
                .where(ProjectRow.developer_id == dev_id)
                .values(developer_id=canonical_id)
            )
            n += result.rowcount or 0
    return n


def entity_counts() -> dict[str, int]:
    """Row counts for the relational tables — used by the backfill summary."""
    tables = {
        "sources": SourceRow,
        "developers": DeveloperRow,
        "areas": AreaRow,
        "projects": ProjectRow,
        "units": UnitRow,
        "availability": AvailabilityRow,
    }
    with session_scope() as session:
        return {
            name: session.scalar(select(func.count()).select_from(table))
            for name, table in tables.items()
        }


_RETIRABLE = {"projects": ProjectRow, "units": UnitRow}


def catalog_now() -> datetime:
    """The database's clock, for use as a run's start marker.

    Taken from the same clock that stamps last_synced_at, so the boundary a
    sweep compares against does not depend on the skew between two machines —
    skew in one direction retires rows the run has just written.
    """
    with session_scope() as session:
        return session.scalar(select(func.clock_timestamp()))


def coverage_for(table: str, source: str, run_started_at: datetime) -> Coverage:
    """Live rows this source has in `table`, and how many the run touched.

    A row the run wrote carries a last_synced_at at or after the moment the run
    started, because the upsert always writes that column even when nothing
    else about the row changed.
    """
    row = _RETIRABLE[table]
    with session_scope() as session:
        existing, touched = session.execute(
            select(
                func.count(row.id),
                func.count(row.id).filter(row.last_synced_at >= run_started_at),
            )
            .join(SourceRow, SourceRow.id == row.source_id)
            .where(SourceRow.name == source, row.deleted_at.is_(None))
        ).one()
    return Coverage(existing=existing, touched=touched)


def retire_absent(table: str, source: str, run_started_at: datetime) -> int:
    """Mark every live row of this source the run did not touch as retired.

    An UPDATE, never a DELETE: the row is the only record that the project or
    unit ever existed, and a re-listing clears deleted_at through the upsert.
    """
    row = _RETIRABLE[table]
    with session_scope() as session:
        result = session.execute(
            update(row)
            .where(
                row.source_id.in_(select(SourceRow.id).where(SourceRow.name == source)),
                row.deleted_at.is_(None),
                row.last_synced_at < run_started_at,
            )
            .values(deleted_at=func.now())
        )
        return result.rowcount
