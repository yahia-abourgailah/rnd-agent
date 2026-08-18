"""Reject query parameters an endpoint does not declare.

FastAPI ignores unrecognised query parameters, which is the most dangerous
failure mode this API had: `?zone=New Cairo` on `/insights/property-mix` — an
endpoint that takes no zone — returned national figures with a 200. A caller
filtering a dashboard by zone got an unfiltered chart and no indication of it.

A wrong answer with a success status is worse than an error, so an unknown
parameter is now a 400 naming what is supported instead.
"""

from collections.abc import Iterator

from fastapi import Request
from fastapi.dependencies.models import Dependant


class UnsupportedParameter(Exception):
    """Raised when a request carries a query parameter the route does not take.

    Carries the supported set so the response can tell the caller what to use
    rather than only what was wrong.
    """

    def __init__(self, path: str, unknown: list[str], supported: list[str]):
        self.path = path
        self.unknown = unknown
        self.supported = supported
        super().__init__(f"{', '.join(unknown)} not supported on {path}")


def _walk(dependant: Dependant) -> Iterator[str]:
    """Query parameter aliases declared by a dependant and everything under it.

    Walked by hand rather than with FastAPI's flatten helper, which is private
    and has moved between versions — this is the one thing the guard cannot
    afford to get wrong, since a name it fails to see becomes a rejected valid
    request.
    """
    for param in dependant.query_params:
        yield param.alias
    for sub in dependant.dependencies:
        yield from _walk(sub)


def supported_params(route) -> set[str]:
    """Every query parameter a route accepts, including via sub-dependencies.

    Flattened rather than read off the endpoint signature: a parameter supplied
    by a shared dependency is still one the caller may legitimately send.
    """
    return set(_walk(route.dependant))


def reject_unknown_params(request: Request) -> None:
    """Fail a request carrying parameters its route does not declare."""
    route = request.scope.get("route")
    if route is None or not hasattr(route, "dependant"):
        return

    supported = supported_params(route)
    unknown = sorted(set(request.query_params) - supported)
    if unknown:
        raise UnsupportedParameter(request.url.path, unknown, sorted(supported))
