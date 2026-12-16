"""Typed application settings, read from environment variables prefixed with ``RESEARCH_``.

Secrets (database passwords, provider keys) come only from the environment or a local ``.env``
file that is never committed. See ``.env.example`` at the repository root.
"""

from functools import lru_cache
from typing import Literal, Self
from urllib.parse import urlsplit

from pydantic import AliasChoices, Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.domain.research.routing import parse_paths

Environment = Literal["local", "test", "ci", "staging", "production"]

_LOCAL_DATABASE_URL = "postgresql+psycopg://research_app:research_app_dev@127.0.0.1:5432/research"


# Hosts that name the visitor's own computer. A web page served from one of them is a local
# development server; the desktop app's own origins (tauri://localhost, http://tauri.localhost)
# are not web pages anyone else can serve, so they stay allowed everywhere (ADR-029).
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "[::1]"})


def _is_local_web_origin(origin: str) -> bool:
    parts = urlsplit(origin.strip())
    if parts.scheme not in {"http", "https"}:
        return False
    host = (parts.hostname or "").rstrip(".").lower()
    return host in _LOCAL_HOSTS or (host.endswith(".localhost") and host != "tauri.localhost")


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
    # tests only; "oidc" checks bearer access tokens issued by an OpenID provider (ADR-029).
    auth_mode: Literal["dev", "oidc"] = "dev"
    # The OpenID provider whose access tokens the API accepts, e.g.
    # https://login.example.org/realms/research. Clients find it through GET /api/v1/meta.
    oidc_issuer: str | None = None
    # The audience (`aud`) every access token must name: this API.
    oidc_audience: str | None = None
    # Public clients registered with the provider for the web app and the desktop app. The
    # desktop one defaults to the web one.
    oidc_web_client_id: str | None = None
    oidc_desktop_client_id: str | None = None
    oidc_scopes: str = "openid profile email offline_access"
    # Sent as the `audience` parameter of the authorization request, for providers that issue
    # API access tokens only when asked for one (Auth0, for example). Keycloak ignores it.
    oidc_authorize_audience: str | None = None
    # Tolerance for clock differences when checking token expiry and issue times.
    oidc_clock_skew_seconds: int = Field(default=60, ge=0, le=300)
    # The oldest desktop app version this server works with; older apps ask to be updated.
    min_desktop_version: str = Field(default="0.1.0", pattern=r"^\d+\.\d+\.\d+$")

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

    # Object storage for uploaded files and pipeline artifacts. "filesystem" keeps them under
    # storage_path (local work and tests); "s3" talks to MinIO or any S3-compatible store.
    storage_backend: Literal["filesystem", "s3"] = "filesystem"
    storage_path: str = ".data/objects"
    s3_endpoint_url: str | None = "http://127.0.0.1:9000"
    s3_bucket: str = "research-documents"
    s3_region: str = "us-east-1"
    s3_access_key: SecretStr | None = None
    s3_secret_key: SecretStr | None = None

    # Ingestion. Uploads above the limit are refused before anything is stored.
    upload_max_bytes: int = Field(default=50 * 1024 * 1024, gt=0)
    parser_timeout_seconds: int = Field(default=120, gt=0)
    parser_max_pages: int = Field(default=300, gt=0)
    parser_memory_bytes: int = Field(default=1536 * 1024 * 1024, gt=0)

    # "builtin" is the deterministic rule-based extractor that needs no provider; "anthropic"
    # uses Claude for extraction and an independent Claude call for support checks (V3).
    extractor: Literal["builtin", "anthropic"] = "builtin"
    anthropic_api_key: SecretStr | None = Field(
        default=None,
        validation_alias=AliasChoices("ANTHROPIC_API_KEY", "RESEARCH_ANTHROPIC_API_KEY"),
    )
    extraction_model: str = "claude-opus-5-5"
    verification_model: str = "claude-sonnet-5-5"
    extraction_token_budget: int = Field(default=400_000, gt=0)

    # Provider keys that organizations store in settings are sealed with envelope encryption
    # under this master key (32 random bytes, base64; `pnpm api:cli generate-credentials-key`).
    # It never goes into the database. Without it, keys cannot be stored or used.
    credentials_key: SecretStr | None = None
    # Master keys that may still have wrapped stored keys, comma-separated, while they are
    # being re-wrapped under the current one (`pnpm api:cli rewrap-credentials`).
    credentials_previous_keys: SecretStr | None = None
    # Whether a stored endpoint may point at this machine or a private network (Ollama, a lab
    # server). Defaults to allowed for local work and refused elsewhere.
    allow_private_model_endpoints: bool | None = None

    # Search index (ADR-007). "qdrant" talks to a Qdrant server. "memory" keeps the index inside
    # the process: it is lost on exit and not shared with other processes, so it is for tests.
    vector_backend: Literal["qdrant", "memory"] = "qdrant"
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_api_key: SecretStr | None = None
    qdrant_timeout_seconds: int = Field(default=60, gt=0)
    index_prefix: str = Field(default="research", pattern=r"^[a-z][a-z0-9_]{0,30}$")

    # Embeddings. "hashing" is the built-in lexical embedding that needs no model. "http" calls
    # a service with the common POST /embeddings contract and sends document text to it.
    embedder: Literal["hashing", "http"] = "hashing"
    embedding_dimensions: int = Field(default=384, ge=32, le=8192)
    embedding_url: str | None = None
    embedding_model: str | None = None
    embedding_model_version: str = "1"
    embedding_api_key: SecretStr | None = None
    embedding_send_dimensions: bool = False

    retrieval_mode: Literal["keyword", "dense", "hybrid"] = "hybrid"
    retrieval_top_k: int = Field(default=10, ge=1, le=50)
    retrieval_candidates: int = Field(default=50, ge=10, le=500)
    reranker: Literal["none", "lexical"] = "none"

    # Answers. "builtin" quotes the best-matching sentences and writes nothing of its own;
    # "anthropic" drafts with Claude and checks support with an independent Claude call.
    synthesizer: Literal["builtin", "anthropic"] = "builtin"
    synthesis_model: str = "claude-opus-5-5"
    research_top_k: int = Field(default=8, ge=1, le=50)
    research_max_statements: int = Field(default=6, ge=1, le=20)
    research_token_budget: int = Field(default=60_000, gt=0)
    # Paths the router may add to text search for search and ask, comma-separated: structured,
    # graph, graphrag_local, graphrag_global. GraphRAG stays off until it shows a benefit on
    # the evaluation (see docs/architecture/graphrag.md).
    research_routed_paths: str = "structured"
    # Counter-evidence for answers and hypotheses (Evidence Policy rule C7). "builtin" finds
    # sentences that share words with a statement and contain a contrast cue, and marks them
    # as qualifying; "anthropic" asks Claude to judge each passage; "none" turns it off.
    counterevidence: Literal["builtin", "anthropic", "none"] = "builtin"
    counterevidence_model: str = "claude-opus-5-5"
    counterevidence_top_k: int = Field(default=8, ge=1, le=30)
    counterevidence_max_findings: int = Field(default=3, ge=1, le=10)

    # GraphRAG community index. "builtin" writes extractive reports from the graph and needs
    # no provider; "anthropic" writes them with Claude under a token budget per build.
    graphrag_reporter: Literal["builtin", "anthropic"] = "builtin"
    graphrag_report_model: str = "claude-sonnet-5-5"
    graphrag_report_token_budget: int = Field(default=200_000, ge=0)
    graphrag_max_model_reports: int = Field(default=200, ge=0)
    # "accepted": only machine- or human-verified relationships (ADR-013); "not_rejected"
    # also proposed ones.
    graphrag_review_policy: Literal["accepted", "not_rejected"] = "accepted"
    graphrag_include_citations: bool = True
    graphrag_resolution: float = Field(default=1.0, ge=0.1, le=10)
    graphrag_max_levels: int = Field(default=4, ge=1, le=6)
    # Request a new build whenever the graph changes.
    graphrag_rebuild_on_change: bool = False

    worker_poll_seconds: float = Field(default=2.0, gt=0)
    worker_lease_seconds: int = Field(default=900, ge=60)
    worker_max_attempts: int = Field(default=3, ge=1)

    @property
    def effective_migration_database_url(self) -> str:
        return self.migration_database_url or self.database_url

    @property
    def oidc_scope_list(self) -> list[str]:
        return [scope for scope in self.oidc_scopes.replace(",", " ").split() if scope]

    @property
    def private_model_endpoints_allowed(self) -> bool:
        if self.allow_private_model_endpoints is not None:
            return self.allow_private_model_endpoints
        return self.environment in {"local", "test", "ci"}

    @model_validator(mode="after")
    def _require_explicit_configuration_outside_local(self) -> Self:
        if self.environment in {"staging", "production"}:
            if self.database_url == _LOCAL_DATABASE_URL:
                raise ValueError("RESEARCH_DATABASE_URL must be set explicitly outside local use")
            if self.auth_mode == "dev":
                raise ValueError("RESEARCH_AUTH_MODE=dev is not allowed in staging or production")
            if any(_is_local_web_origin(origin) for origin in self.cors_origins):
                raise ValueError("localhost CORS origins are not allowed in staging or production")
            if self.storage_backend != "s3":
                raise ValueError("RESEARCH_STORAGE_BACKEND must be s3 in staging or production")
            if self.vector_backend != "qdrant":
                raise ValueError("RESEARCH_VECTOR_BACKEND must be qdrant in staging or production")
        if self.auth_mode == "oidc":
            missing = [
                name
                for name, value in (
                    ("RESEARCH_OIDC_ISSUER", self.oidc_issuer),
                    ("RESEARCH_OIDC_AUDIENCE", self.oidc_audience),
                    ("RESEARCH_OIDC_WEB_CLIENT_ID", self.oidc_web_client_id),
                )
                if not value
            ]
            if missing:
                raise ValueError(f"RESEARCH_AUTH_MODE=oidc needs {', '.join(missing)}")
            issuer = self.oidc_issuer or ""
            if self.environment not in {"local", "test", "ci"} and not issuer.startswith(
                "https://"
            ):
                raise ValueError("RESEARCH_OIDC_ISSUER must be an https URL outside local use")
            if "openid" not in self.oidc_scope_list:
                raise ValueError("RESEARCH_OIDC_SCOPES must include openid")
            # ID tokens name the client as their audience. If the API's audience were a client
            # id, an ID token could be replayed as an access token.
            if self.oidc_audience in {self.oidc_web_client_id, self.oidc_desktop_client_id}:
                raise ValueError("RESEARCH_OIDC_AUDIENCE must name the API, not one of its clients")
        key = self.anthropic_api_key
        has_key = key is not None and bool(key.get_secret_value())
        if self.extractor == "anthropic" and not has_key:
            raise ValueError("RESEARCH_EXTRACTOR=anthropic needs ANTHROPIC_API_KEY")
        if self.synthesizer == "anthropic" and not has_key:
            raise ValueError("RESEARCH_SYNTHESIZER=anthropic needs ANTHROPIC_API_KEY")
        if self.counterevidence == "anthropic" and not has_key:
            raise ValueError("RESEARCH_COUNTEREVIDENCE=anthropic needs ANTHROPIC_API_KEY")
        if self.graphrag_reporter == "anthropic" and not has_key:
            raise ValueError("RESEARCH_GRAPHRAG_REPORTER=anthropic needs ANTHROPIC_API_KEY")
        try:
            parse_paths(self.research_routed_paths)
        except ValueError as error:
            raise ValueError(f"RESEARCH_ROUTED_PATHS: {error}") from error
        if self.embedder == "http" and not (self.embedding_url and self.embedding_model):
            raise ValueError(
                "RESEARCH_EMBEDDER=http needs RESEARCH_EMBEDDING_URL and RESEARCH_EMBEDDING_MODEL"
            )
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
