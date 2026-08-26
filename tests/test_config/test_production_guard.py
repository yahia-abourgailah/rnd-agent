"""Production refuses to start with a configuration that is silently open.

Both of the settings checked here failed *open*: an empty API_KEY served every
endpoint to anyone who could reach the host, and it went unnoticed for a day
because nothing about a running API looks wrong. A startup failure is loud; a
quiet 200 is not.
"""

import pytest

from config.settings import Settings

SAFE = {
    "env": "production",
    "api_key": "a-strong-shared-secret",
    "cors_origins": "https://crm.example.com",
    "database_url": "postgresql+psycopg://app:s3cret@host/db",
    "database_readonly_url": "postgresql+psycopg://ro:s3cret@host/db",
}


def _settings(**overrides):
    return Settings(**{**SAFE, **overrides})


def test_a_correct_production_config_starts():
    _settings().assert_production_ready()


def test_an_empty_api_key_refuses_to_start():
    """The failure that served the whole catalogue openly."""
    with pytest.raises(RuntimeError, match="API_KEY is empty"):
        _settings(api_key="").assert_production_ready()


def test_a_wildcard_origin_refuses_to_start():
    """A wildcard plus one shared key is how the key reaches a browser bundle."""
    with pytest.raises(RuntimeError, match="wildcard"):
        _settings(cors_origins="*").assert_production_ready()


def test_a_missing_readonly_url_refuses_to_start():
    """Without it the chatbot's generated SQL runs as the owner."""
    with pytest.raises(RuntimeError, match="DATABASE_READONLY_URL"):
        _settings(database_readonly_url="").assert_production_ready()


def test_every_problem_is_reported_at_once():
    """So a deploy is not fixed one restart at a time."""
    with pytest.raises(RuntimeError) as caught:
        _settings(api_key="", cors_origins="*").assert_production_ready()

    assert "API_KEY" in str(caught.value)
    assert "wildcard" in str(caught.value)


def test_development_stays_permissive():
    """Local dev runs without a key on purpose; the guard must not block it."""
    _settings(env="development", api_key="", cors_origins="*").assert_production_ready()


class TestOrigins:
    def test_origins_are_split_and_stripped(self):
        parsed = _settings(cors_origins=" https://a.com , https://b.com ").allowed_origins

        assert parsed == ["https://a.com", "https://b.com"]

    def test_no_origins_means_no_cross_origin_access(self):
        """Correct when the CRM proxies through its own backend, as it should."""
        assert _settings(cors_origins="").allowed_origins == []


def test_a_compose_fallback_password_refuses_to_start():
    """The passwords docker-compose substitutes when .env was never filled in.

    They are real credentials on a dev laptop and a published secret anywhere
    else, and a container started with them looks entirely healthy.
    """
    with pytest.raises(RuntimeError, match="compose fallback password"):
        _settings(
            database_url="postgresql+psycopg://app:app_local_dev@host/db"
        ).assert_production_ready()


def test_the_read_only_role_is_checked_for_the_fallback_too():
    with pytest.raises(RuntimeError, match="DATABASE_READONLY_URL"):
        _settings(
            database_readonly_url="postgresql+psycopg://ro:ro_local_dev@host/db"
        ).assert_production_ready()
