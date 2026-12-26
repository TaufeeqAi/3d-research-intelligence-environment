"""OIDC sign-in against PostgreSQL (ADR-029): a token resolves to the user registered under its
issuer and subject, and only that user."""

from collections.abc import Iterator
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, update

from app.core.config import Settings
from app.domain.vocabulary import RecordStatus, Role
from app.infrastructure.postgres.provisioning import add_user, provision_tenant
from app.infrastructure.postgres.tables.identity import memberships, tenants, users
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


@pytest.mark.parametrize(
    "status", [status for status in RecordStatus if status is not RecordStatus.ACTIVE]
)
@pytest.mark.parametrize("suspended", ["user", "tenant"])
def test_a_valid_token_of_an_inactive_user_or_tenant_is_refused_at_once(
    oidc_client: TestClient,
    owner_engine: Engine,
    provider: FakeProvider,
    suspended: str,
    status: RecordStatus,
) -> None:
    """The provider knows nothing of the suspension and the token is valid for minutes to come,
    so the status is read again for every request. The answer is the one a stranger gets."""
    subject = f"leaving-{uuid4().hex}"
    lab = provision_tenant(
        owner_engine,
        name="Leaving Lab",
        slug=f"leaving-{uuid4().hex[:10]}",
        organization_name="Leaving Lab",
        admin_subject=subject,
        admin_display_name="Leaving Admin",
        admin_issuer=ISSUER,
    )
    token = bearer(provider.token(subject))
    assert oidc_client.get("/api/v1/me", headers=token).status_code == 200
    table, identifier = (
        (users, lab.admin_user_id) if suspended == "user" else (tenants, lab.tenant_id)
    )

    with owner_engine.begin() as connection:
        connection.execute(update(table).where(table.c.id == identifier).values(status=status))
    refused = oidc_client.get("/api/v1/me", headers=token)
    stranger = oidc_client.get(
        "/api/v1/me", headers=bearer(provider.token(f"stranger-{uuid4().hex}"))
    )

    assert refused.status_code == 401
    assert refused.json()["detail"] == stranger.json()["detail"]
    assert "invalid_token" in refused.headers["www-authenticate"]
    listed = oidc_client.get("/api/v1/workspaces", headers=token)
    assert listed.status_code == 401

    with owner_engine.begin() as connection:
        connection.execute(
            update(table).where(table.c.id == identifier).values(status=RecordStatus.ACTIVE)
        )
    assert oidc_client.get("/api/v1/me", headers=token).status_code == 200


def test_a_role_taken_away_is_gone_with_the_next_request(
    oidc_client: TestClient, owner_engine: Engine, provider: FakeProvider
) -> None:
    """Roles come from the memberships, never from a claim of the token."""
    subject = f"moved-{uuid4().hex}"
    lab = provision_tenant(
        owner_engine,
        name="Moving Lab",
        slug=f"moving-{uuid4().hex[:10]}",
        organization_name="Moving Lab",
        admin_subject=subject,
        admin_display_name="Moved Admin",
        admin_issuer=ISSUER,
    )
    token = bearer(
        provider.token(subject, roles=["org_admin"], tenant_id=str(uuid4()), scope="org_admin")
    )
    created = oidc_client.post(
        "/api/v1/workspaces",
        headers=token,
        json={"organization_id": str(lab.organization_id), "name": "Before"},
    )
    assert created.status_code == 201, created.text

    with owner_engine.begin() as connection:
        connection.execute(delete(memberships).where(memberships.c.user_id == lab.admin_user_id))

    me = oidc_client.get("/api/v1/me", headers=token).json()
    assert (me["tenant_id"], me["roles"]) == (str(lab.tenant_id), [])
    assert oidc_client.get("/api/v1/workspaces", headers=token).json()["items"] == []
    workspace = f"/api/v1/workspaces/{created.json()['id']}"
    assert oidc_client.get(workspace, headers=token).status_code == 404
