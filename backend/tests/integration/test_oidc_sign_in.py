"""OIDC sign-in against PostgreSQL (ADR-029): a token resolves to the user registered under its
issuer and subject, and only that user."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.core.config import Settings
from app.domain.vocabulary import Role
from app.infrastructure.postgres.provisioning import add_user, provision_tenant
from app.main import create_app
from tests.integration.conftest import TestDatabaseSettings
from tests.support.oidc import AUDIENCE, ISSUER, FakeProvider, rsa_key, verifier_for


@pytest.fixture(scope="module")
def provider() -> FakeProvider:
    return FakeProvider(keys=[rsa_key("integration-key")])


@pytest.fixture(scope="module")
def oidc_client(
    test_database: TestDatabaseSettings,
    owner_engine: Engine,
    provider: FakeProvider,
) -> Iterator[TestClient]:
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=test_database.app_database_url,
        vector_backend="memory",
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_web_client_id="research-web",
    )
    with pytest.MonkeyPatch.context() as patch:
        # The provider's keys come from the fake instead of the network.
        patch.setattr("app.main.access_token_verifier", lambda _: verifier_for(provider))
        app = create_app(settings)
    with TestClient(app) as client:
        yield client


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_a_token_signs_in_the_user_registered_under_its_issuer_and_subject(
    oidc_client: TestClient, owner_engine: Engine, provider: FakeProvider
) -> None:
    subject = f"oidc-{uuid4().hex}"
    tenant = provision_tenant(
        owner_engine,
        name="OIDC Lab",
        slug=f"oidc-{uuid4().hex[:10]}",
        organization_name="OIDC Lab",
        admin_subject=subject,
        admin_display_name="Olivia Admin",
        admin_issuer=ISSUER,
    )

    response = oidc_client.get("/api/v1/me", headers=bearer(provider.token(subject)))

    assert response.status_code == 200
    me = response.json()
    assert me["user_id"] == str(tenant.admin_user_id)
    assert me["tenant_id"] == str(tenant.tenant_id)
    assert me["display_name"] == "Olivia Admin"
    assert [role["role"] for role in me["roles"]] == [Role.ORG_ADMIN.value]


def test_a_subject_nobody_registered_is_refused(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    response = oidc_client.get("/api/v1/me", headers=bearer(provider.token(f"x-{uuid4().hex}")))

    assert response.status_code == 401
    assert "invalid_token" in response.headers["www-authenticate"]


def test_the_same_subject_under_another_issuer_is_someone_else(
    oidc_client: TestClient, owner_engine: Engine, provider: FakeProvider
) -> None:
    """A subject is unique only within its issuer: a development identity with the same
    subject string must not be reachable with a token from the provider."""
    subject = f"shared-{uuid4().hex}"
    tenant = provision_tenant(
        owner_engine,
        name="Dev Lab",
        slug=f"dev-{uuid4().hex[:10]}",
        organization_name="Dev Lab",
        admin_subject=f"{subject}-admin",
        admin_display_name="Dev Admin",
    )
    add_user(
        owner_engine,
        tenant_id=tenant.tenant_id,
        organization_id=tenant.organization_id,
        subject=subject,
        display_name="Dev Researcher",
        role=Role.RESEARCHER,
    )

    response = oidc_client.get("/api/v1/me", headers=bearer(provider.token(subject)))

    assert response.status_code == 401
