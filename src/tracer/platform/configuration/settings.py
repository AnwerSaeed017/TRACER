"""All configuration, read once, validated once.

Values come from environment variables, falling back to ``env/.env`` for local
development. A missing or invalid value stops the process at start-up with a clear message,
rather than failing later on the first request that happens to need it.
"""

from enum import StrEnum
from pathlib import Path
from typing import Final, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

MIN_WEBHOOK_SECRET_LENGTH: Final = 32

ENV_FILE = Path("env/.env")
ASYNC_POSTGRES_SCHEME = "postgresql+asyncpg://"

LogLevel = Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"]


class Environment(StrEnum):
    DEVELOPMENT = "development"
    TEST = "test"
    PRODUCTION = "production"


class LogFormat(StrEnum):
    JSON = "json"
    CONSOLE = "console"


class WebhookSource(BaseModel):
    """A system allowed to send webhooks: which tenant it belongs to, and its signing secrets.

    The tenant comes from this configuration, never from the request: a sender cannot claim to
    be another tenant. Configured as JSON in WEBHOOK_SOURCES, e.g.
    [{"name": "acme-supplier-portal", "tenant_id": "<uuid>", "secrets": ["<32+ characters>"]}]

    ``secrets`` holds 1 to 3 active secrets. Rotation without downtime: add the new secret,
    let the sender switch, then remove the old one; during the overlap either is accepted.
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,62}$")
    tenant_id: UUID
    secrets: tuple[SecretStr, ...] = Field(min_length=1, max_length=3)

    @field_validator("secrets")
    @classmethod
    def _long_enough(cls, value: tuple[SecretStr, ...]) -> tuple[SecretStr, ...]:
        if any(len(s.get_secret_value()) < MIN_WEBHOOK_SECRET_LENGTH for s in value):
            raise ValueError(f"each secret must be at least {MIN_WEBHOOK_SECRET_LENGTH} characters")
        return value


class Connector(BaseModel):
    """Where one tenant's ERP or WMS takes operations (see execution's http_connector)."""

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    tenant_id: UUID
    target: Literal["erp", "wms"]
    base_url: str = Field(pattern=r"^https?://")
    token: SecretStr


class IdentityProvider(BaseModel):
    """One company's OpenID Connect provider (Entra ID, Okta, Google, Keycloak ...).

    [{"name": "acme", "label": "Acme", "tenant_id": "<uuid>", "issuer": "https://...",
      "client_id": "...", "client_secret": "...", "roles": {"<group>": "approver"}}]
    """

    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)

    name: str = Field(pattern=r"^[a-z0-9][a-z0-9-]{1,40}$")
    label: str = Field(min_length=1, max_length=60)  # on the button
    tenant_id: UUID
    issuer: str = Field(pattern=r"^https://|^http://(localhost|127\.0\.0\.1|[a-z-]+)(:\d+)?(/|$)")
    client_id: str
    client_secret: SecretStr
    scope: str = "openid profile email"
    groups_claim: str = "groups"
    roles: dict[str, Literal["viewer", "planner", "approver", "admin"]] = Field(min_length=1)


ModelProviderName = Literal["none", "groq", "gemini", "ollama"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=ENV_FILE,
        env_file_encoding="utf-8-sig",  # tolerate a byte-order mark written by Windows tools
        extra="ignore",  # env/.env also holds settings for later modules
        frozen=True,
        env_ignore_empty=True,  # compose passes every setting, set or not
        hide_input_in_errors=True,  # a bad DATABASE_URL must not print its password
    )

    environment: Environment = Environment.DEVELOPMENT
    log_level: LogLevel = "INFO"
    log_format: LogFormat = LogFormat.JSON

    http_host: str = "127.0.0.1"
    http_port: int = Field(default=8000, ge=1, le=65535)
    http_processes: int = Field(default=1, ge=1, le=32)  # one uses one CPU

    database_url: SecretStr
    database_pool_size: int = Field(default=5, ge=1, le=50)
    database_connect_timeout_seconds: float = Field(default=5.0, gt=0, le=60)
    database_statement_timeout_ms: int = Field(default=5000, ge=100, le=600_000)

    readiness_timeout_seconds: float = Field(default=3.0, gt=0, le=30)
    migrations_dir: Path = Path("migrations")

    outbox_batch_size: int = Field(default=50, ge=1, le=500)
    outbox_lease_seconds: float = Field(default=30.0, ge=1, le=600)
    outbox_max_attempts: int = Field(default=10, ge=1, le=100)
    outbox_backoff_base_seconds: float = Field(default=1.0, gt=0, le=60)
    outbox_backoff_max_seconds: float = Field(default=300.0, gt=0, le=3600)
    outbox_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)

    webhook_sources: tuple[WebhookSource, ...] = ()
    webhook_tolerance_seconds: int = Field(default=300, ge=30, le=900)
    webhook_max_body_bytes: int = Field(default=262_144, ge=1024, le=5_242_880)

    # JSON: [{"tenant_id": "<uuid>", "target": "erp", "base_url": "https://...", "token": "..."}]
    connectors: tuple[Connector, ...] = ()
    connector_timeout_seconds: float = Field(default=20.0, gt=0, le=120)

    identity_providers: tuple[IdentityProvider, ...] = ()
    # Anybody who opens the page may use this tenant. For demonstrations with invented data only.
    demo_tenant: UUID | None = None

    # "none": every step uses its deterministic way. A model only reads signals and writes texts.
    agent_llm_provider: ModelProviderName = "none"
    agent_llm_model: str = ""
    fallback_llm_provider: ModelProviderName = "none"
    fallback_llm_model: str = ""
    # Grades explanations in evaluations. From another provider than the model it grades, unless
    # sharing is allowed here: a model is a lenient judge of its own style.
    judge_llm_provider: ModelProviderName = "none"
    judge_llm_model: str = ""
    allow_shared_llm_provider: bool = False
    groq_api_key: SecretStr = SecretStr("")
    gemini_api_key: SecretStr = SecretStr("")
    ollama_base_url: str = "http://localhost:11434"
    llm_timeout_seconds: float = Field(default=60.0, gt=0, le=300)
    llm_daily_token_budget: int = Field(default=200_000, ge=0)

    planner_time_limit_seconds: float = Field(default=15.0, gt=0, le=60)
    workflow_concurrency: int = Field(default=4, ge=1, le=32)  # cases one worker works on at once
    workflow_poll_interval_seconds: float = Field(default=1.0, gt=0, le=60)
    web_dir: Path = Path("apps/web/dist")  # the built web app, served if it exists

    @field_validator("webhook_sources", "identity_providers")
    @classmethod
    def _unique_names[T: (WebhookSource, IdentityProvider)](
        cls, value: tuple[T, ...]
    ) -> tuple[T, ...]:
        names = [item.name for item in value]
        if len(names) != len(set(names)):
            raise ValueError("names must be unique")
        return value

    @field_validator("database_url")
    @classmethod
    def _require_async_postgres(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith(ASYNC_POSTGRES_SCHEME):
            raise ValueError(f"must start with {ASYNC_POSTGRES_SCHEME}")
        return value

    @property
    def is_production(self) -> bool:
        return self.environment is Environment.PRODUCTION


def load_settings() -> Settings:
    """Read settings from the environment and env/.env. Raises ``ValidationError`` if invalid."""
    return Settings()  # required fields come from the environment
