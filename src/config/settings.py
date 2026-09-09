import os
from enum import StrEnum
from pathlib import Path

from pydantic import Field, field_validator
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

    # --- Redis / Celery (TODO(phase-later)) ---
    redis_url: str = "redis://localhost:6379/0"
    celery_broker_url: str = "redis://localhost:6379/1"

    # --- LLM extraction (ScrapeGraphAI) ---
    openai_api_key: str = ""
    # ScrapeGraphAI expects a provider-prefixed model id, e.g. "openai/gpt-4o-mini"
    # or "ollama/llama3" for a local model. Keep the "openai/" prefix for any
    # OpenAI-COMPATIBLE endpoint (vLLM, LiteLLM, an internal gateway) — the
    # prefix selects the API dialect, not the vendor.
    extraction_model: str = "openai/gpt-4o-mini"
    # Point at a self-hosted / company gateway that speaks the OpenAI API.
    # Empty means "use the real OpenAI endpoint".
    llm_base_url: str = ""
    # Context window for the model. Only needed for models ScrapeGraphAI does
    # not know (it defaults to 8192 and logs a warning otherwise).
    llm_model_tokens: int | None = None

    # --- Chatbot agent (LangGraph, question -> SQL over the warehouse) ---
    # Self-hosted model behind an OpenAI-compatible endpoint. The id is
    # unprefixed here (init_chat_model takes the provider separately), unlike
    # ScrapeGraphAI's "openai/..." form above. Endpoint and key are shared with
    # extraction: LLM_BASE_URL + OPENAI_API_KEY.
    chatbot_model: str = "gemma-4"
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

    # --- Crawling ---
    # User-Agent sent on every request (both httpx and Playwright). Neutral by
    # design: it identifies the traffic as an automated research crawler without
    # naming the operator. Override via USER_AGENT in .env per environment; put
    # a reachable contact address there so site owners can reach the team.
    user_agent: str = "MarketIntelBot/1.0 (+mailto:research-bot@example.com)"
    playwright_headless: bool = True
    default_request_timeout_seconds: float = 30.0
    default_rate_limit_per_host_seconds: float = Field(
        default=2.0,
        description="Minimum delay between requests to the same host.",
    )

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

    @property
    def sources_registry_path(self) -> Path:
        """
        Per-environment source registry: config/sources.<env>.yaml if it
        exists, else config/sources.yaml. Lets dev crawl a fake/demo source
        while prod crawls the real ones — adding a source stays one YAML edit.
        """
        env_specific = CONFIG_DIR / f"sources.{self.env.value}.yaml"
        return env_specific if env_specific.exists() else CONFIG_DIR / "sources.yaml"


settings = Settings()

# Back-compat constant for callers that imported this directly. Prefer
# settings.sources_registry_path so the choice stays environment-aware.
SOURCES_REGISTRY_PATH = settings.sources_registry_path
