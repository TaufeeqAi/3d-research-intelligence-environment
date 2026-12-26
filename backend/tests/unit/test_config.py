import pytest
from pydantic import ValidationError

from app.core.config import Environment, Settings
from app.main import create_app


def test_local_defaults_are_usable_without_configuration() -> None:
    settings = Settings(_env_file=None, environment="local")

    assert settings.database_url.startswith("postgresql+psycopg://")
    assert settings.effective_migration_database_url == settings.database_url


def test_migration_url_is_separate_when_configured() -> None:
    settings = Settings(
        _env_file=None,
        environment="local",
        migration_database_url="postgresql+psycopg://owner:pw@db:5432/research",
    )

    assert settings.effective_migration_database_url.startswith("postgresql+psycopg://owner")


def test_production_requires_an_explicit_database_url() -> None:
    with pytest.raises(ValidationError, match="RESEARCH_DATABASE_URL"):
        Settings(_env_file=None, environment="production", cors_origins=["https://app.example"])


def test_production_rejects_localhost_cors_origins() -> None:
    with pytest.raises(ValidationError, match="CORS"):
        Settings(
            _env_file=None,
            environment="production",
            auth_mode="oidc",
            database_url="postgresql+psycopg://app:pw@db.internal:5432/research",
        )


def test_production_rejects_development_sign_in() -> None:
    with pytest.raises(ValidationError, match="RESEARCH_AUTH_MODE"):
        Settings(
            _env_file=None,
            environment="production",
            database_url="postgresql+psycopg://app:pw@db.internal:5432/research",
            cors_origins=["https://app.example"],
        )


def test_application_starts_in_oidc_mode_without_reaching_the_provider() -> None:
    """The provider is asked for its keys on the first token, so a provider that is down
    does not stop the API from starting (ADR-029)."""
    settings = Settings(
        _env_file=None,
        environment="test",
        auth_mode="oidc",
        oidc_issuer="http://127.0.0.1:9/realms/research",
        oidc_audience="research-api",
        oidc_web_client_id="research-web",
    )

    app = create_app(settings)

    assert app.state.identity is not None


def test_the_api_audience_must_not_be_a_client_id() -> None:
    with pytest.raises(ValidationError, match="RESEARCH_OIDC_AUDIENCE"):
        Settings(
            _env_file=None,
            environment="test",
            auth_mode="oidc",
            oidc_issuer="http://127.0.0.1:8080/realms/research",
            oidc_audience="research-web",
            oidc_web_client_id="research-web",
        )


PRODUCTION = {
    "_env_file": None,
    "environment": "production",
    "database_url": "postgresql+psycopg://app:pw@db.internal:5432/research",
    "auth_mode": "oidc",
    "oidc_issuer": "https://login.example.org/realms/research",
    "oidc_audience": "research-api",
    "oidc_web_client_id": "research-web",
    "storage_backend": "s3",
    "rate_limit_store": "redis",
    "redis_url": "redis://cache.internal:6379/0",
    "rate_limit_secret": "0" * 32,
    "allowed_hosts": ["research.example.org"],
}


def test_production_allows_the_desktop_app_origins() -> None:
    """The desktop app's own origins are not local web servers (ADR-029)."""
    origins = [
        "https://app.example",
        "tauri://localhost",
        "http://tauri.localhost",
        "https://tauri.localhost",
    ]

    settings = Settings(**PRODUCTION, cors_origins=origins)  # type: ignore[arg-type]

    assert settings.cors_origins == origins


@pytest.mark.parametrize(
    "origin",
    [
        "http://localhost:5173",
        "http://LOCALHOST:3000",
        "http://127.0.0.1:5173",
        "http://[::1]:8080",
        "https://dev.localhost",
        "http://localhost.:5173",
    ],
)
def test_production_refuses_local_web_origins(origin: str) -> None:
    with pytest.raises(ValidationError, match="CORS"):
        Settings(**PRODUCTION, cors_origins=["https://app.example", origin])  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("environment", "setting", "required"),
    [
        ("local", None, False),
        ("ci", None, False),
        ("staging", None, True),
        ("production", None, True),
        ("production", False, False),
        ("local", True, True),
    ],
)
def test_production_requires_the_parser_to_be_isolated_unless_told_otherwise(
    environment: Environment, setting: bool | None, required: bool
) -> None:
    settings = Settings.model_construct(environment=environment, require_parser_isolation=setting)
    assert settings.parser_isolation_required is required


@pytest.mark.parametrize("days", [0, -1, 366])
def test_an_api_token_can_neither_live_for_ever_nor_have_no_life(days: int) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, api_token_max_days=days)


def test_an_api_token_lives_at_most_90_days_unless_a_deployment_says_otherwise() -> None:
    assert Settings(_env_file=None).api_token_max_days == 90
    assert Settings(_env_file=None, api_token_max_days=365).api_token_max_days == 365


# ------------------------------------------------------------- limits and web protection
def test_a_server_for_local_work_needs_nothing_for_its_limits() -> None:
    settings = Settings(_env_file=None)

    assert settings.rate_limit_store == "memory"
    assert settings.api_docs_enabled
    assert "127.0.0.1" in settings.server_names


@pytest.mark.parametrize("environment", ["staging", "production"])
@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"rate_limit_store": "memory"}, "RESEARCH_RATE_LIMIT_STORE must be redis"),
        ({"redis_url": None}, "needs RESEARCH_REDIS_URL"),
        ({"rate_limit_secret": None}, "RESEARCH_RATE_LIMIT_SECRET"),
        ({"rate_limit_secret": "short"}, "RESEARCH_RATE_LIMIT_SECRET"),
        ({"allowed_hosts": []}, "RESEARCH_ALLOWED_HOSTS must be set"),
    ],
)
def test_a_deployed_server_does_not_start_without_its_protection(
    environment: str, changes: dict[str, object], words: str
) -> None:
    values = {**PRODUCTION, "cors_origins": ["https://app.example"], "environment": environment}
    Settings(**values)  # type: ignore[arg-type]

    with pytest.raises(ValidationError, match=words):
        Settings(**{**values, **changes})  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("changes", "words"),
    [
        ({"rate_limit_store": "redis"}, "needs RESEARCH_REDIS_URL"),
        ({"limit_reads": (100, 50)}, "RESEARCH_LIMIT_READS"),
        ({"at_once_exports": (5, 2, 9)}, "RESEARCH_AT_ONCE_EXPORTS"),
        ({"limit_searches": (0, 5)}, "limit_searches"),
        ({"trusted_proxies": ["proxy.internal"]}, "RESEARCH_TRUSTED_PROXIES must hold"),
        ({"trusted_proxies": ["0.0.0.0/0"]}, "must not name every address"),
        ({"trusted_proxies": ["::/0"]}, "must not name every address"),
        ({"allowed_hosts": ["*"]}, "RESEARCH_ALLOWED_HOSTS must hold"),
        ({"allowed_hosts": ["https://research.example.org"]}, "RESEARCH_ALLOWED_HOSTS must hold"),
        ({"allowed_hosts": ["research.example.org:443"]}, "RESEARCH_ALLOWED_HOSTS must hold"),
        ({"allowed_hosts": ["*."]}, "RESEARCH_ALLOWED_HOSTS must hold"),
    ],
)
def test_a_limit_or_a_name_that_cannot_work_is_refused_at_the_start(
    changes: dict[str, object], words: str
) -> None:
    with pytest.raises(ValidationError, match=words):
        Settings(_env_file=None, **changes)  # type: ignore[arg-type]


def test_limits_are_read_from_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RESEARCH_LIMIT_READS", "[5, 50]")
    monkeypatch.setenv("RESEARCH_AT_ONCE_MODEL_WORK", "[1, 2, 3]")
    monkeypatch.setenv("RESEARCH_TRUSTED_PROXIES", '["10.0.0.0/8"]')
    settings = Settings(_env_file=None)

    assert settings.limit_reads == (5, 50)
    assert settings.at_once_model_work == (1, 2, 3)
    assert settings.trusted_proxies == ["10.0.0.0/8"]
