import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from api.routes import (
    chat,
    console,
    feedback,
    health,
    insights,
    launches,
    monitoring,
    projects,
)
from api.security import require_api_key
from api.strict_params import UnsupportedParameter, reject_unknown_params
from chatbot_agent.checkpointer import conversation_checkpointer
from chatbot_agent.graph import build_graph
from config.settings import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Hold one checkpointer + graph for the process lifetime.

    A failure here degrades /chat to 503 rather than taking the whole API down —
    the insight endpoints do not depend on the agent.
    """
    # Before anything is served: a misconfigured production instance should
    # fail to start rather than serve openly, which is how this one served
    # every endpoint without a key for a day.
    settings.assert_production_ready()

    try:
        with conversation_checkpointer() as checkpointer:
            app.state.chat_graph = build_graph(checkpointer)
            yield
    except Exception:
        logger.exception("Chat agent unavailable; serving the rest of the API")
        app.state.chat_graph = None
        yield


app = FastAPI(title="Launch Intelligence API", lifespan=lifespan)

# The CRM dashboard (React/Next.js, built by the full-stack team) runs on a
# different origin, which the browser blocks unless this API opts in. Set
# CORS_ORIGINS to the CRM's origin; leaving it empty means no cross-origin
# browser access at all, which is correct when the CRM proxies through its own
# backend as it should.
#
# A wildcard here plus one shared API key is how the key ends up readable in a
# browser bundle, so production refuses to start with one — see
# settings.assert_production_ready.
if settings.allowed_origins:
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_methods=["GET", "POST"],
        allow_headers=["X-API-Key", "Content-Type"],
    )

@app.exception_handler(UnsupportedParameter)
def unsupported_parameter(request: Request, exc: UnsupportedParameter) -> JSONResponse:
    """400 rather than 422: the request is well-formed, it just asks for
    something this endpoint does not offer."""
    return JSONResponse(
        status_code=status.HTTP_400_BAD_REQUEST,
        content={
            "error": "unsupported_parameter",
            "detail": f"{', '.join(exc.unknown)} is not supported on {exc.path}",
            "supported": exc.supported,
        },
    )


# /health and /health/ready stay open: a probe that needs a key reports an
# outage the first time a key rotates. Neither takes a parameter to police.
# Everything that returns data is gated behind the API key and rejects query
# parameters it does not declare.
_guards = [Depends(require_api_key), Depends(reject_unknown_params)]

app.include_router(health.router)
app.include_router(launches.router, dependencies=_guards)
app.include_router(feedback.router, dependencies=_guards)
app.include_router(insights.router, dependencies=_guards)
app.include_router(monitoring.router, dependencies=_guards)
app.include_router(chat.router, dependencies=_guards)
app.include_router(projects.router, dependencies=_guards)

# The console page itself carries no data and no key — it prompts for one and
# calls the same guarded endpoints the browser would. Gating the page behind
# the key it exists to collect would leave nowhere to type it.
if settings.console_enabled:
    app.include_router(console.router)
