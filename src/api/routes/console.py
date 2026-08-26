"""A browser console for exercising the API by hand.

Swagger at /docs describes the contract; this answers the different question of
whether the numbers coming back look right — it renders rows as a table and
surfaces the response envelope (coverage, freshness, formula version) that is
the first thing to check before trusting a chart.

The page holds no secret: the key is typed in and kept in sessionStorage on the
caller's machine. It is still off by default in production, because publishing
a map of every endpoint to anyone who finds the URL serves no one.
"""

from pathlib import Path

from fastapi import APIRouter
from fastapi.responses import FileResponse

CONSOLE_PAGE = Path(__file__).resolve().parent.parent / "static" / "console.html"

router = APIRouter(tags=["console"])


@router.get("/console", include_in_schema=False)
def console() -> FileResponse:
    return FileResponse(CONSOLE_PAGE, media_type="text/html")
