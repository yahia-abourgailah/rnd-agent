import os
from enum import StrEnum
from pathlib import Path

from pydantic import AliasChoices, Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parent.parent
CONFIG_DIR = Path(__file__).resolve().parent

# Which .env file to load is itself chosen by an environment variable, so the
# same image runs in dev/staging/prod just by pointing ENV_FILE at a different
# file (or, in prod, by injecting real env vars and leaving ENV_FILE unset).
ENV_FILE = os.environ.get("ENV_FILE", ".env")


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


#: What docker-compose.yml substitutes when the real passwords are absent.
#: Reaching production means .env was never filled in on that host.
_DEV_DEFAULT_PASSWORDS = ("app_local_dev", "ro_local_dev")

#: Client name given to API_KEY, which predates named keys.
LEGACY_CLIENT = "default"

#: Shorter than this is guessable at internet request rates.
MINIMUM_KEY_LENGTH = 32


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ENV_FILE, extra="ignore")

    env: Environment = Environment.DEVELOPMENT

    # --- Database (TODO(phase-later): consumed once db/engine.py is implemented) ---
    database_url: str = "postgresql+psycopg://launch_intel:launch_intel@localhost:5432/launch_intel"
    # Separate least-privilege credentials for anything that runs SQL authored
    # by an LLM (chatbot_agent). Falls back to database_url so local dev works
    # out of the box — production MUST point this at a GRANT SELECT-only role.
    # The read-only transaction in chatbot_agent/tools/postgres.py is the
    # backstop; this is the primary defence.
    database_readonly_url: str = ""

    # --- Scraper database (the R&D scraper project's tai_ai_db) ---
    # Where the catalogue is collected FROM. The scraper project crawls Nawy
    # and Property Finder on its own schedule and publishes them in
    # `realestate.*`; collect/scraper_db.py reads those tables instead of
    # fetching the portals a second time. Read-only credentials are enough and
    # are what this should hold.
    scraper_db_url: str = ""

    # --- Redis / Celery (TODO(phase-later)) ---
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"

    # --- LLM (the chatbot agent is the only thing that calls one) ---
    #
    # Each of these accepts the VLLM_* spelling the platform team hands out
    # alongside our own. One field, several names: two fields holding the same
    # credential is how one of them ends up stale and the other ends up wrong.
    # OPENAI_API_KEY is kept because it is what this was called before the LLM
    # extraction stage was retired — but the key is the company gateway's, not
    # OpenAI's, and the name said otherwise for months.
    llm_api_key: str = Field(
        default="",
        validation_alias=AliasChoices(
            "VLLM_API_KEY", "LLM_API_KEY", "OPENAI_API_KEY"
        ),
    )
    #: Self-hosted / company gateway that speaks the OpenAI API. Empty means the
    #: real OpenAI endpoint.
    llm_base_url: str = Field(
        default="", validation_alias=AliasChoices("VLLM_BASE_URL", "LLM_BASE_URL")
    )

    # --- Chatbot agent (LangGraph, question -> SQL over the warehouse) ---
    # The model id is unprefixed here; init_chat_model takes the provider
    # separately.
    chatbot_model: str = Field(
        default="gemma-4", validation_alias=AliasChoices("VLLM_MODEL", "CHATBOT_MODEL")
    )
    # Hard caps on LLM-authored SQL: server-side cancel for runaway scans, and a
    # row cap so a SELECT * on launches can't flood the model's context.
    chatbot_sql_timeout_seconds: float = 15.0
    chatbot_sql_max_rows: int = 100
    # Token budget for the conversation replayed to the model each turn.
    # gemma-4 has a 32k window; this leaves room for the system prompt, the
    # tool schemas and the answer. Without a bound the node replayed the whole
    # thread — including every SQL result — and a long conversation eventually
    # exceeded the window mid-session.
    chatbot_context_tokens: int = 16000

    # --- Slack (TODO(phase-later)) ---
    slack_bot_token: str = ""
    slack_alert_channel: str = "#launch-alerts"

    # --- API auth ---
    # Shared secret the CRM backend sends as the `X-API-Key` header. Set via the
    # API_KEY env var. Empty = auth disabled (local dev only); production MUST set
    # a strong value. Lives server-side on the caller — never in browser code.
    api_key: str = ""

    # Additional named keys, "client:key" comma-separated:
    #   API_KEYS=crm:sk_abc,reports:sk_def
    # One key shared by every caller cannot be rotated without an outage and
    # cannot say who made a request. A name per caller gives both.
    api_keys: str = ""

    # Serve the hand-testing console at /console. Unset means "on outside
    # production": useful everywhere it is safe, and not advertised where a
    # stranger could find it. Set ENABLE_CONSOLE=true to override.
    enable_console: bool | None = None

    # Origins the browser may call this API from, comma-separated. Empty means
    # same-origin only. "*" is accepted outside production and refused inside
    # it — a wildcard plus a shared key is how the key ends up in a bundle.
    cors_origins: str = ""

    # A collection that reached less than this share short of the catalogue may
    # not retire what it missed. Sized above the churn a healthy run shows and
    # far below a partial scrape: at 5%, a Nawy run reaching 1,744 of 1,835
    # projects still sweeps, while one truncated at 1,500 does not.
    absence_max_shortfall: float = 0.05

    log_level: str = "INFO"

    @property
    def readonly_database_url(self) -> str:
        """Least-privilege URL for LLM-authored SQL; the main URL if unset."""
        return self.database_readonly_url or self.database_url

    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def api_credentials(self) -> dict[str, str]:
        """{client name: key}, merging the legacy single key with the named ones."""
        credentials = {}
        if self.api_key:
            credentials[LEGACY_CLIENT] = self.api_key
        for entry in self.api_keys.split(","):
            entry = entry.strip()
            if not entry:
                continue
            name, _, key = entry.partition(":")
            credentials[name.strip()] = key.strip()
        return credentials

    @property
    def console_enabled(self) -> bool:
        """Whether to mount /console. Off in production unless asked for."""
        if self.enable_console is None:
            return not self.is_production
        return self.enable_console

    @property
    def allowed_origins(self) -> list[str]:
        """Parsed CORS origins. Empty list = no cross-origin browser access."""
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @field_validator("enable_console", mode="before")
    @classmethod
    def _blank_means_unset(cls, value):
        """A key left blank in .env is unset, not an empty value.

        The templates document both of these as "leave blank" and both are
        `| None`, but a blank line reaches pydantic as "" rather than as an
        absent key — so copying .env.example verbatim, which is step one of
        every setup, crashed the process before it read a single row.
        """
        return None if isinstance(value, str) and not value.strip() else value

    @field_validator("api_keys")
    @classmethod
    def _entries_are_named(cls, value: str) -> str:
        for entry in value.split(","):
            entry = entry.strip()
            if not entry:
                continue
            name, separator, key = entry.partition(":")
            if not separator or not name.strip() or not key.strip():
                raise ValueError(
                    f"API_KEYS entry {entry!r} is not 'client:key'. Every key "
                    "needs a name so it can be revoked on its own."
                )
        return value

    def assert_production_ready(self) -> None:
        """Refuse to start production with a configuration that is silently open.

        Every check here guards a failure that is invisible from outside: the
        API answers 200 either way. An empty API_KEY served every endpoint to
        anyone who could reach the host for a day; a wildcard CORS origin
        invites the shared key into browser code where it is readable; a
        compose fallback password is a published credential.
        """
        if not self.is_production:
            return
        problems = []
        credentials = self.api_credentials
        if not credentials:
            problems.append(
                "No API keys are configured (API_KEY / API_KEYS), which "
                "disables authentication"
            )
        weak = sorted(
            name for name, key in credentials.items() if len(key) < MINIMUM_KEY_LENGTH
        )
        if weak:
            problems.append(
                f"API keys for {', '.join(weak)} are shorter than "
                f"{MINIMUM_KEY_LENGTH} characters; generate them with "
                "`python -c \"import secrets; print(secrets.token_urlsafe(32))\"`"
            )
        if "*" in self.allowed_origins:
            problems.append("CORS_ORIGINS is a wildcard; name the CRM's origin")
        if not self.database_readonly_url:
            problems.append(
                "DATABASE_READONLY_URL is unset, so the chatbot would run its "
                "generated SQL as the owner"
            )
        if not self.scraper_db_url:
            problems.append(
                "SCRAPER_DB_URL is unset, so collection has nothing to read "
                "and the catalogue would silently stop being refreshed"
            )
        for name, url in (
            ("DATABASE_URL", self.database_url),
            ("DATABASE_READONLY_URL", self.database_readonly_url),
        ):
            if any(password in url for password in _DEV_DEFAULT_PASSWORDS):
                problems.append(
                    f"{name} still carries a compose fallback password; set "
                    "POSTGRES_APP_PASSWORD and POSTGRES_RO_PASSWORD in .env"
                )
        if problems:
            raise RuntimeError(
                "Refusing to start in production:\n  - " + "\n  - ".join(problems)
            )


settings = Settings()
