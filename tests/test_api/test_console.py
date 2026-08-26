"""The hand-testing console: served where it helps, absent where it does not."""

import pytest
from fastapi.testclient import TestClient

from api.routes.console import CONSOLE_PAGE
from config.settings import Settings


def _settings(**overrides):
    return Settings(**{"env": "development", **overrides})


def test_the_page_exists_where_the_route_looks_for_it():
    """An installed copy misses files pyproject does not declare as package data."""
    assert CONSOLE_PAGE.is_file()


def test_the_console_is_served_in_development():
    from api.main import app

    if not _settings().console_enabled:
        pytest.skip("console disabled in this environment")
    response = TestClient(app).get("/console")
    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]


def test_it_is_off_by_default_in_production():
    assert _settings(env="production").console_enabled is False


def test_production_can_turn_it_on_deliberately():
    assert _settings(env="production", enable_console=True).console_enabled is True


def test_development_can_turn_it_off():
    assert _settings(enable_console=False).console_enabled is False


def test_the_page_carries_no_baked_in_key():
    """It prompts for a key; it must never ship one."""
    page = CONSOLE_PAGE.read_text()
    assert "sk_" not in page


def test_it_stays_out_of_the_openapi_schema():
    """It is a page, not part of the contract the frontend generates from."""
    from api.main import app

    assert "/console" not in app.openapi()["paths"]
