"""An unknown query parameter must fail, not be ignored.

The bug this closes is the quiet kind: `?zone=New Cairo` on an endpoint with no
zone parameter returned national figures with a 200, so a dashboard filtered by
zone showed unfiltered data and looked fine doing it.

The coverage here is a matrix rather than a spot check — every endpoint is sent
every *other* endpoint's parameters — because the failure is per-endpoint and a
sample would miss exactly the one nobody thought of.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.dependencies import get_session
from api.main import app
from api.security import require_api_key
from api.strict_params import supported_params


def _api_routes(router) -> list[APIRoute]:
    """Recurse into included routers.

    This FastAPI version keeps an included router as a wrapper object rather
    than flattening its routes into app.routes, so a flat scan finds only
    /docs and /openapi.json — and a matrix built from it is silently empty.
    """
    found = []
    for route in getattr(router, "routes", []):
        if isinstance(route, APIRoute):
            found.append(route)
        elif hasattr(route, "original_router"):
            found.extend(_api_routes(route.original_router))
    return found


#: Routes that deliberately carry neither the API key nor the parameter guard.
#: /health and /health/ready are probes — one for liveness, one for readiness —
#: and /console is a static page. A probe that needs a key reports an outage the
#: first time a key rotates, and probes get called with cache-busting junk on
#: the query string. Listed by hand rather than derived from the dependencies,
#: so a data route that forgets the guard fails the matrix below instead of
#: quietly excusing itself from it.
OPEN_ROUTES = frozenset({"/health", "/health/ready", "/console"})


def _guarded_routes() -> list[APIRoute]:
    """Every GET route that reads data."""
    return [
        route
        for route in _api_routes(app)
        if "GET" in route.methods and route.path not in OPEN_ROUTES
    ]


def _sample_path(route: APIRoute) -> str:
    """A concrete URL for the route, with any path parameter filled in."""
    return route.path.replace("{project_id}", "00000000-0000-0000-0000-000000000000")


class Unreachable:
    """A session that fails loudly if anything touches it.

    Rejection has to happen before the database dependency resolves, or a bad
    request still costs a connection — and on a route whose handler would have
    thrown, the caller would get a 500 instead of a usable 400.
    """

    def __getattr__(self, name):
        raise AssertionError(f"database reached via .{name} on a rejected request")


@pytest.fixture
def client():
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: Unreachable()
    yield TestClient(app)
    app.dependency_overrides.clear()


def _matrix() -> list[tuple[str, str]]:
    """(path, parameter) for every parameter some other endpoint declares and
    this one does not."""
    routes = _guarded_routes()
    everything = set().union(*(supported_params(r) for r in routes))
    return [
        (_sample_path(route), param)
        for route in routes
        for param in sorted(everything - supported_params(route))
    ]


@pytest.mark.parametrize(("path", "param"), _matrix())
def test_an_endpoint_rejects_a_parameter_another_endpoint_owns(client, path, param):
    response = client.get(path, params={param: "whatever"})

    assert response.status_code == 400, f"{path} silently accepted {param}"
    body = response.json()
    assert body["error"] == "unsupported_parameter"
    assert param in body["detail"]


def test_the_error_names_what_is_supported(client):
    """So the caller can fix the request from the response alone."""
    response = client.get("/insights/property-mix", params={"developer": "Palm Hills"})

    body = response.json()
    assert body["supported"] == ["dedup", "source", "zone"]
    assert "/insights/property-mix" in body["detail"]


def test_a_completely_unknown_parameter_is_rejected_too():
    """Not only parameters that exist elsewhere — anything undeclared."""
    app.dependency_overrides[require_api_key] = lambda: None
    app.dependency_overrides[get_session] = lambda: Unreachable()
    try:
        response = TestClient(app).get("/insights/zones", params={"lmit": "5"})
        assert response.status_code == 400
        assert "lmit" in response.json()["detail"]
    finally:
        app.dependency_overrides.clear()


def test_every_unknown_parameter_is_listed_not_just_the_first(client):
    response = client.get("/insights/zones", params={"zone": "x", "developer": "y"})

    detail = response.json()["detail"]
    assert "developer" in detail and "zone" in detail


def test_declared_parameters_still_reach_the_endpoint(client):
    """The guard must not reject what an endpoint does accept — proven by the
    request getting far enough to touch the stubbed session."""
    with pytest.raises(AssertionError, match="database reached"):
        client.get("/insights/zones", params={"source": "nawy", "limit": "5"})


def test_a_request_with_no_parameters_is_untouched(client):
    with pytest.raises(AssertionError, match="database reached"):
        client.get("/insights/property-mix")


def test_every_open_route_really_is_open():
    """The exclusion list is a claim about those routes; check it holds.

    A data endpoint added to OPEN_ROUTES to quiet a failure would otherwise
    disappear from the matrix silently, which is the whole bug class again.
    """
    open_routes = {route.path for route in _api_routes(app)} & OPEN_ROUTES
    for path in open_routes:
        # Open means "answers without a key", not "answers 200". A readiness
        # probe reporting 503 because the database is down is doing its job;
        # only an auth refusal contradicts the claim being tested.
        assert TestClient(app).get(path).status_code not in (401, 403), (
            f"{path} is listed as open but does not answer without a key"
        )
