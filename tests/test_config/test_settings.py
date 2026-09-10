"""
Tests for the layered configuration: env vars beat defaults, blanks mean unset,
and no secret has a real default baked in.
"""

import pytest

from config.settings import Environment, Settings


def test_defaults_are_development(monkeypatch):
    monkeypatch.delenv("ENV", raising=False)
    settings = Settings(_env_file=None)
    assert settings.env is Environment.DEVELOPMENT
    assert settings.is_production is False


def test_env_var_overrides_default(monkeypatch):
    monkeypatch.setenv("ENV", "production")
    monkeypatch.delenv("VLLM_MODEL", raising=False)
    monkeypatch.setenv("CHATBOT_MODEL", "gemma-4-xl")
    settings = Settings(_env_file=None)
    assert settings.env is Environment.PRODUCTION
    assert settings.is_production is True
    assert settings.chatbot_model == "gemma-4-xl"


def test_a_blank_value_means_unset_not_empty(monkeypatch):
    """Copying .env.example verbatim is step one of every setup, and a key left
    blank there arrives as "" rather than as an absent key. Optional settings
    have to survive that or the process dies before reading a row."""
    monkeypatch.setenv("ENABLE_CONSOLE", "")
    settings = Settings(_env_file=None)

    assert settings.enable_console is None
    assert settings.console_enabled is True  # not production


def test_secrets_have_no_baked_in_defaults(monkeypatch):
    for name in ("VLLM_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY",
                 "SLACK_BOT_TOKEN", "SCRAPER_DB_URL", "API_KEY"):
        monkeypatch.delenv(name, raising=False)
    settings = Settings(_env_file=None)

    assert settings.llm_api_key == ""
    assert settings.slack_bot_token == ""
    assert settings.scraper_db_url == ""
    assert settings.api_key == ""


@pytest.mark.parametrize("name", ["VLLM_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY"])
def test_the_llm_key_answers_to_the_name_the_platform_team_hands_out(monkeypatch, name):
    """The gateway's own docs call it VLLM_API_KEY, and ours called it
    OPENAI_API_KEY back when an OpenAI client used it. Pasting the credentials
    under either spelling has to work, or it lands in .env, is ignored, and the
    chatbot answers 502 with nothing in the config obviously wrong."""
    for other in ("VLLM_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.delenv(other, raising=False)
    monkeypatch.setenv(name, "k-from-the-gateway")

    assert Settings(_env_file=None).llm_api_key == "k-from-the-gateway"


@pytest.mark.parametrize(
    ("name", "field", "value"),
    [
        ("VLLM_BASE_URL", "llm_base_url", "https://vllm.internal/v1"),
        ("LLM_BASE_URL", "llm_base_url", "https://vllm.internal/v1"),
        ("VLLM_MODEL", "chatbot_model", "gemma-4-xl"),
        ("CHATBOT_MODEL", "chatbot_model", "gemma-4-xl"),
    ],
)
def test_the_endpoint_and_model_take_both_spellings(monkeypatch, name, field, value):
    for other in ("VLLM_BASE_URL", "LLM_BASE_URL", "VLLM_MODEL", "CHATBOT_MODEL"):
        monkeypatch.delenv(other, raising=False)
    monkeypatch.setenv(name, value)

    assert getattr(Settings(_env_file=None), field) == value
