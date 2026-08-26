"""The metric registry is the single definition of every published metric.

A registry that drifts from the endpoints is worse than none — it reads as
authoritative while being wrong. These assert it stays attached: every endpoint
has an entry, every entry has an endpoint, and the envelope reads its versions
from here rather than keeping a copy.
"""

import pytest
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient

from api.envelope import DEPRECATED_FIELDS, FORMULA_VERSIONS
from api.main import app
from api.registry import REGISTRY, deprecated_fields, formula_versions
from api.security import require_api_key

#: Describes the API rather than the data, so it has no metric definition.
NOT_A_METRIC = {"glossary"}


def _insights_slugs() -> set[str]:
    def walk(router):
        found = []
        for route in getattr(router, "routes", []):
            if isinstance(route, APIRoute):
                found.append(route)
            elif hasattr(route, "original_router"):
                found.extend(walk(route.original_router))
        return found

    return {
        r.path.rsplit("/", 1)[-1]
        for r in walk(app)
        if r.path.startswith("/insights/")
    } - NOT_A_METRIC


@pytest.fixture
def client():
    app.dependency_overrides[require_api_key] = lambda: None
    yield TestClient(app)
    app.dependency_overrides.clear()


def test_every_endpoint_has_a_definition():
    """An endpoint missing from the registry publishes numbers nobody defined."""
    assert _insights_slugs() <= set(REGISTRY)


def test_every_definition_has_an_endpoint():
    """An entry outliving its endpoint is a claim about a calculation nobody runs."""
    assert set(REGISTRY) <= _insights_slugs()


def test_the_envelope_reads_its_versions_from_the_registry():
    """Not a copy: one place to change, so they cannot disagree."""
    assert FORMULA_VERSIONS == formula_versions()
    assert DEPRECATED_FIELDS == deprecated_fields()


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_a_definition_is_filled_in(name):
    """Placeholders in a registry are worse than gaps — they look answered."""
    metric = REGISTRY[name]

    assert metric.question.endswith("?")
    assert metric.numerator and metric.denominator
    assert metric.formula_version.endswith("-v1")
    assert metric.owner


@pytest.mark.parametrize("name", sorted(REGISTRY))
def test_a_narrowed_metric_says_what_it_excludes(name):
    """The exclusion is the surprising part; a metric that narrows silently is
    the failure the whole trust layer exists to stop."""
    metric = REGISTRY[name]
    narrowed = {"price-distribution", "delivery-pipeline", "payment-terms", "product-gaps"}

    if name in narrowed:
        assert metric.exclusions, f"{name} narrows its denominator but says nothing"


def test_the_price_distribution_entry_carries_the_missingness_finding():
    """docs/analysis/2026-08-26-price-missingness.md measured the skew; the
    registry is how that reaches a tooltip instead of staying in a document."""
    caveats = " ".join(REGISTRY["price-distribution"].caveats).lower()

    assert "leans cheap" in caveats
    assert "coverage varies" in caveats


def test_the_glossary_serves_every_definition(client):
    body = client.get("/insights/glossary").json()

    assert {m["name"] for m in body["metrics"]} == set(REGISTRY)


def test_the_glossary_needs_no_database(client):
    """No session dependency is overridden here — it answers from the registry
    alone, so a database outage does not take the definitions with it."""
    assert client.get("/insights/glossary").status_code == 200


def test_the_glossary_is_still_behind_the_api_key():
    """It describes the data model, which is not public."""
    app.dependency_overrides.clear()
    from config.settings import settings

    if not settings.api_credentials:
        pytest.skip("auth disabled locally without API_KEY / API_KEYS")
    assert TestClient(app).get("/insights/glossary").status_code == 401
