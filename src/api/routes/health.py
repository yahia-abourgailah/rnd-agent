"""Liveness and readiness.

Two endpoints because they answer different questions and have different
consequences. `/health` says the process is up; the container healthcheck polls
it every ten seconds and a failure restarts the container, so it does no I/O and
cannot fail for a reason that a restart will not fix.

`/health/ready` says whether this instance can actually serve, and is what a
load balancer or a deploy should gate on. Both stay unauthenticated: a probe
that needs a key is a probe that reports an outage the first time a key rotates.
"""

import logging

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from api.dependencies import get_session
from collect.scraper_db import SCRAPER_SOURCE, ScraperDb
from db.tables import Project

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/health")
def health() -> dict[str, str]:
    """Liveness. No I/O — see the module docstring."""
    return {"status": "ok"}


def _catalogue(session: Session) -> dict:
    """Whether our own database is reachable and holds a catalogue.

    An empty catalogue is not ready. The API answers every insights endpoint
    with zeroes rather than an error when the tables are empty, which reads as
    "the market is empty" to whoever is looking at the dashboard.
    """
    projects = session.scalar(
        select(func.count()).select_from(Project).where(Project.deleted_at.is_(None))
    )
    return {"reachable": True, "projects": projects, "ok": bool(projects)}


def _scraper() -> dict:
    """Whether the source we collect from is reachable.

    Reported but never fatal. The API serves the catalogue out of our own
    database; the scraper's database matters at collection time, hours later.
    Failing readiness on it would take a working API offline over a problem
    that stops nothing it is currently doing.
    """
    last_updated = ScraperDb().last_updated(SCRAPER_SOURCE["nawy"])
    return {
        "reachable": True,
        "last_updated": last_updated.isoformat() if last_updated else None,
    }


@router.get("/health/ready")
def ready(response: Response, session: Session = Depends(get_session)) -> dict:
    """Readiness: can this instance serve a real answer right now?

    Only our own database gates the verdict. Everything else is reported so an
    operator can see it without gating traffic on it.
    """
    checks: dict[str, dict] = {}

    try:
        session.execute(text("select 1"))
        checks["database"] = _catalogue(session)
    except Exception as exc:
        logger.exception("readiness: database unreachable")
        checks["database"] = {"reachable": False, "ok": False, "error": str(exc)}

    try:
        checks["scraper_db"] = _scraper()
    except (SQLAlchemyError, RuntimeError, OSError) as exc:
        # Logged without a traceback: an unreachable upstream is an operational
        # fact, not a defect in this process, and a stack trace every ten
        # seconds buries the ones that matter.
        logger.warning("readiness: scraper database unreachable (%s)", exc)
        checks["scraper_db"] = {"reachable": False, "error": str(exc)}

    ready = checks["database"].get("ok", False)
    if not ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return {"status": "ready" if ready else "not_ready", "checks": checks}
