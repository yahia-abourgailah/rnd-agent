"""Scoping shared by every endpoint that reads the catalogue.

One definition of "the deduped market" and one definition of "a zone", so two
endpoints cannot drift into disagreeing about what they mean.
"""

from sqlalchemy import case, func, or_, select
from sqlalchemy.orm import aliased

from db.tables import Amenity, Area, Project, ProjectAmenity, Source, Unit

#: The canonical side of an area's self-link. A duplicate area points at the row
#: another source's spelling was merged into.
CanonicalArea = aliased(Area, name="canonical_area")


def canonical_area_name():
    """The zone's real name, whichever source's spelling a project is filed
    under.

    Areas are deduplicated across sources but nothing resolved that at read
    time, so "New Cairo" and "New Cairo City" counted as two zones and every
    zone figure was split between them.
    """
    return func.coalesce(CanonicalArea.name, Area.name)


def canonical_area_city():
    """The zone's city, taken from the canonical row even when that is NULL.

    Not COALESCE: a canonical area with no city is a real answer, not a missing
    one, so falling back to the duplicate's city splits the zone again. Nawy's
    "New Cairo" carries no city while Property Finder's "New Cairo City" says
    "Cairo", which produced two "New Cairo" rows of 383 and 140.
    """
    return case(
        (Area.canonical_id.isnot(None), CanonicalArea.city),
        else_=Area.city,
    )


def join_areas(stmt):
    """Join a Project-based statement to its area and that area's canonical."""
    return stmt.join(Area, Area.id == Project.area_id).outerjoin(
        CanonicalArea, CanonicalArea.id == Area.canonical_id
    )


def live_projects():
    """Projects the source still lists.

    A project a portal has withdrawn keeps its row — it is the only record the
    project existed — so every read has to say it wants the live ones.
    """
    return Project.deleted_at.is_(None)


def live_units():
    """Units the source still lists. The project-level counterpart is applied
    by `scoped`, which every project read already goes through."""
    return Unit.deleted_at.is_(None)


def zone_filter(zone: str):
    """Match a zone by its canonical name, or by the spelling a caller happens
    to hold, so an older name finds rows rather than an empty result."""
    return or_(
        func.lower(canonical_area_name()) == zone.lower(),
        func.lower(Area.name) == zone.lower(),
    )


def amenities_for(session, canonical_project_id):
    """The facilities a project offers, gathered across every source reporting it.

    Read through canonical_id rather than off the project row: only Property
    Finder publishes amenities, so when Nawy wins canonical the facilities sit on
    the duplicate that every deduplicated query filters out. 1,285 projects carry
    amenities; only 790 of those rows are canonical.
    """
    canonical = func.coalesce(Project.canonical_id, Project.id)
    return sorted(
        session.scalars(
            select(Amenity.name)
            .select_from(ProjectAmenity)
            .join(Project, Project.id == ProjectAmenity.project_id)
            .join(Amenity, Amenity.id == ProjectAmenity.amenity_id)
            .where(canonical == canonical_project_id)
            .distinct()
        ).all()
    )


def scoped(
    stmt,
    source: str | None,
    zone: str | None,
    dedup: bool = True,
    areas_joined: bool = False,
):
    """Apply the shared dedup, source and zone filters to a Project query.

    `dedup=True` counts only canonical projects, so cross-source duplicates are
    not double-counted.

    The source filter is a subquery rather than a join so that it composes with
    a caller that already selects the source name; joining twice raises "table
    name sources specified more than once".

    Retired projects are excluded unconditionally: a withdrawn project is not a
    smaller market, it is one that no longer exists, and no endpoint has ever
    wanted to count one.

    `areas_joined` must be True when the caller has already joined the area and
    its canonical — the zone filter needs those columns, so it cannot avoid the
    join the way the source filter does, and the caller is the only one that
    knows.
    """
    stmt = stmt.where(live_projects())
    if dedup:
        stmt = stmt.where(Project.canonical_id.is_(None))
    if source:
        stmt = stmt.where(
            Project.source_id.in_(select(Source.id).where(Source.name == source))
        )
    if zone:
        if not areas_joined:
            stmt = join_areas(stmt)
        stmt = stmt.where(zone_filter(zone))
    return stmt
