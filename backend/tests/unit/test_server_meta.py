"""GET /api/v1/meta tells a client, before it signs in, which server it reached and how to
sign in (ADR-029)."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app import __version__
from app.api.routes.meta import sign_in_method
from app.core.config import Settings


def oidc_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "auth_mode": "oidc",
        "oidc_issuer": "http://127.0.0.1:8080/realms/research/",
        "oidc_audience": "research-api",
        "oidc_web_client_id": "research-web",
    }
    values.update(overrides)
    return Settings(_env_file=None, **values)  # type: ignore[arg-type]


def test_meta_is_public_and_names_the_server(client: TestClient) -> None:
    response = client.get("/api/v1/meta")

    assert response.status_code == 200
    assert response.json() == {
        "service": "research-api",
        "version": __version__,
        "api_version": "1",
        "min_desktop_version": "0.1.0",
        "environment": "test",
        "sign_in": {"mode": "dev"},
    }
    assert response.headers["cache-control"] == "public, max-age=60"


def test_oidc_sign_in_is_described_without_secrets() -> None:
    method = sign_in_method(oidc_settings(oidc_authorize_audience="https://api.example"))

    assert method.model_dump() == {
        "mode": "oidc",
        "issuer": "http://127.0.0.1:8080/realms/research",
        "web_client_id": "research-web",
        "desktop_client_id": "research-web",
        "scopes": ["openid", "profile", "email", "offline_access"],
        "audience": "https://api.example",
    }


def test_the_desktop_app_may_have_its_own_client() -> None:
    method = sign_in_method(oidc_settings(oidc_desktop_client_id="research-desktop"))

    assert method.model_dump()["desktop_client_id"] == "research-desktop"


@pytest.mark.parametrize(
    ("missing", "variable"),
    [
        ("oidc_issuer", "RESEARCH_OIDC_ISSUER"),
        ("oidc_audience", "RESEARCH_OIDC_AUDIENCE"),
        ("oidc_web_client_id", "RESEARCH_OIDC_WEB_CLIENT_ID"),
    ],
)
def test_oidc_mode_needs_its_provider_settings(missing: str, variable: str) -> None:
    with pytest.raises(ValidationError, match=variable):
        oidc_settings(**{missing: None})


def test_a_provider_outside_local_use_must_be_https() -> None:
    with pytest.raises(ValidationError, match="https"):
        oidc_settings(
            environment="production",
            database_url="postgresql+psycopg://app:pw@db.internal:5432/research",
            cors_origins=["https://app.example"],
            storage_backend="s3",
        )


def test_scopes_must_ask_for_an_id_token() -> None:
    with pytest.raises(ValidationError, match="openid"):
        oidc_settings(oidc_scopes="profile email")


def test_the_minimum_desktop_version_is_a_plain_version() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, environment="test", min_desktop_version="latest")
