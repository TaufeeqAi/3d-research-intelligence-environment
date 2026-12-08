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


def test_application_does_not_start_in_a_sign_in_mode_that_is_not_built() -> None:
    settings = Settings(_env_file=None, environment="test", auth_mode="oidc")

    with pytest.raises(NotImplementedError, match="OIDC"):
        create_app(settings)
