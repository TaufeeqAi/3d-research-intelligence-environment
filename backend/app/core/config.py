"""Typed application settings, read from environment variables prefixed with ``RESEARCH_``.

Secrets (database passwords, provider keys) come only from the environment or a local ``.env``
file that is never committed. See ``.env.example`` at the repository root.
"""

from functools import lru_cache
from typing import Literal, Self

from pydantic import AliasChoices, Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "ci", "staging", "production"]

_LOCAL_DATABASE_URL = "postgresql+psycopg://research_app:research_app_dev@127.0.0.1:5432/research"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="RESEARCH_",
        # The backend runs from backend/, so also read the repository-level .env file.
        env_file=(".env", "../.env"),
        env_file_encoding="utf-8",
        extra="ignore",
        populate_by_name=True,
    )

    environment: Environment = "local"
    service_name: str = Field(
        default="research-api",
        validation_alias=AliasChoices("OTEL_SERVICE_NAME", "RESEARCH_SERVICE_NAME"),
    )
    log_level: str = "INFO"
    log_format: Literal["json", "console"] = "json"

    database_url: str = _LOCAL_DATABASE_URL
    migration_database_url: str | None = Field(
        default=None,
        description="Schema-owner connection used by Alembic. Falls back to database_url.",
    )
    database_pool_size: int = 5

    # "dev" trusts a header that names a registered user. It is for local work and automated
    # tests only; "oidc" is the production mode and is not implemented yet.
    auth_mode: Literal["dev", "oidc"] = "dev"

    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://tauri.localhost",
            "https://tauri.localhost",
            "tauri://localhost",
        ]
    )

    # Standard OpenTelemetry variable names, also read from .env. Spans are exported only when
    # an endpoint is configured, e.g. the local collector at http://127.0.0.1:4318.
    otel_exporter_otlp_endpoint: str | None = Field(
        default=None, validation_alias=AliasChoices("OTEL_EXPORTER_OTLP_ENDPOINT")
    )
    otel_sdk_disabled: bool = Field(
        default=False, validation_alias=AliasChoices("OTEL_SDK_DISABLED")
    )

    @property
    def effective_migration_database_url(self) -> str:
        return self.migration_database_url or self.database_url

    @model_validator(mode="after")
    def _require_explicit_configuration_outside_local(self) -> Self:
        if self.environment in {"staging", "production"}:
            if self.database_url == _LOCAL_DATABASE_URL:
                raise ValueError("RESEARCH_DATABASE_URL must be set explicitly outside local use")
            if self.auth_mode == "dev":
                raise ValueError("RESEARCH_AUTH_MODE=dev is not allowed in staging or production")
            if any("localhost" in origin for origin in self.cors_origins):
                raise ValueError("localhost CORS origins are not allowed in staging or production")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
