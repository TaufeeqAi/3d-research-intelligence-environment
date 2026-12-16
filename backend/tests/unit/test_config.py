import pytest
from pydantic import ValidationError

from app.core.config import Settings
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
