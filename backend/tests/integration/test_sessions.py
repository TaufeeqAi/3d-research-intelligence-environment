"""Ending sessions on the server against PostgreSQL (ADR-035, SEC-ID-5), and API tokens beside
the access tokens of an OpenID provider."""

import time
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, select, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.domain.vocabulary import Role
from app.infrastructure.postgres.provisioning import add_user, provision_tenant
from app.infrastructure.postgres.tables.governance import audit_events
from app.infrastructure.postgres.tables.identity import users
from app.main import create_app
from tests.integration.access_lab import Program, bearer
from tests.integration.conftest import TestDatabaseSettings, as_tenant
from tests.support.oidc import AUDIENCE, ISSUER, FakeProvider, rsa_key, verifier_for


@pytest.fixture(scope="module")
def provider() -> FakeProvider:
    return FakeProvider(keys=[rsa_key("session-key")])


@pytest.fixture(scope="module")
def api(
    test_database: TestDatabaseSettings, owner_engine: Engine, provider: FakeProvider
) -> Iterator[TestClient]:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=str(test_database.app_database_url),
        vector_backend="memory",
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_web_client_id="research-web",
    )
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr("app.main.access_token_verifier", lambda _: verifier_for(provider))
        app = create_app(settings)
    with TestClient(app) as client:
        yield client


@dataclass
class Person:
    """Somebody with one or more sessions at the provider."""

    api: TestClient
    provider: FakeProvider
    subject: str
    user_id: UUID
    tenant_id: UUID
    organization_id: UUID

    def session(self, began: int = -30, **claims: Any) -> str:
        """An access token of a session that began some seconds ago (or ahead)."""
        return self.provider.token(self.subject, iat=int(time.time()) + began, **claims)

    def request(self, token: str, method: str, path: str, json: Any = None) -> Any:
        return self.api.request(method, f"/api/v1{path}", json=json, headers=bearer(token))

    def status(self, token: str) -> int:
        return int(self.request(token, "GET", "/me").status_code)

    def api_token(self, session: str, **fields: Any) -> dict[str, Any]:
        body = {
            "organization_id": str(self.organization_id),
            "name": "nightly import",
            "scopes": ["read"],
            "expires_in_days": 5,
            **fields,
        }
        response = self.request(session, "POST", "/api-tokens", body)
        assert response.status_code == 201, response.text
        return response.json()  # type: ignore[no-any-return]


@pytest.fixture
def admin(api: TestClient, owner_engine: Engine, provider: FakeProvider) -> Person:
    subject = f"session-{uuid4().hex}"
    lab = provision_tenant(
        owner_engine,
        name="Session Lab",
        slug=f"session-{uuid4().hex[:10]}",
        organization_name="Session Lab",
        admin_subject=subject,
        admin_display_name="Sasha Admin",
        admin_issuer=ISSUER,
    )
    return Person(api, provider, subject, lab.admin_user_id, lab.tenant_id, lab.organization_id)


@pytest.fixture
def member(admin: Person, owner_engine: Engine) -> Person:
    return colleague(admin, owner_engine, Role.RESEARCHER)


def colleague(admin: Person, engine: Engine, role: Role) -> Person:
    subject = f"member-{uuid4().hex}"
    user_id = add_user(
        engine,
        tenant_id=admin.tenant_id,
        organization_id=admin.organization_id,
        subject=subject,
        display_name=f"Morgan {role.value}",
        role=role,
        issuer=ISSUER,
    )
    return Person(
        admin.api, admin.provider, subject, user_id, admin.tenant_id, admin.organization_id
    )


def ended_events(engine: Engine, user_id: UUID) -> list[Any]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                select(audit_events).where(
                    audit_events.c.object_id == user_id,
                    audit_events.c.action == "user.sessions_ended",
                )
            )
        )


# --------------------------------------------------------------------- signing out everywhere
def test_signing_out_everywhere_ends_every_session_of_that_person_only(
    owner_engine: Engine, admin: Person, member: Person
) -> None:
    laptop, phone, colleagues = member.session(-600), member.session(-30), admin.session()
    assert [member.status(laptop), member.status(phone), admin.status(colleagues)] == [200] * 3

    ended = member.request(laptop, "POST", "/me/sessions/end", {})

    assert ended.status_code == 200, ended.text
    assert ended.json()["revoked_tokens"] == 0
    for session in (laptop, phone):
        refused = member.request(session, "GET", "/me")
        assert (refused.status_code, refused.json()["code"]) == (401, "session_ended")
    # Renewed with a refresh token from before: a new access token of an old session.
    assert member.status(member.session(+2, auth_time=int(time.time()) - 600)) == 401
    # Signed in again.
    assert member.status(member.session(+2, auth_time=int(time.time()) + 2)) == 200
    assert admin.status(colleagues) == 200
    (event,) = ended_events(owner_engine, member.user_id)
    assert (event.actor_id, event.api_token_id) == (member.user_id, None)


def test_api_tokens_go_with_the_sessions_only_when_asked(member: Person) -> None:
    session = member.session()
    program = Program(member.api, member.api_token(session)["secret"])

    member.request(session, "POST", "/me/sessions/end", {})
    assert program.status() == 200

    again = member.session(+2)
    ended = member.request(again, "POST", "/me/sessions/end", {"revoke_api_tokens": True})
    assert ended.json()["revoked_tokens"] == 1
    assert program.refusal() == "this API token was revoked"


def test_ending_sessions_again_never_moves_the_time_back(
    owner_engine: Engine, app_engine: Engine, member: Person
) -> None:
    later = datetime.now(UTC) + timedelta(hours=1)
    with owner_engine.begin() as connection:
        connection.execute(
            update(users).where(users.c.id == member.user_id).values(sessions_valid_from=later)
        )
    with app_engine.begin() as connection:
        as_tenant(connection, member.tenant_id)
        ended = connection.execute(
            text("SELECT end_user_sessions(:id)"), {"id": member.user_id}
        ).scalar_one()
    assert ended == later


# ------------------------------------------------------------------------ by an administrator
def test_an_administrator_ends_the_sessions_and_tokens_of_a_member(
    owner_engine: Engine, admin: Person, member: Person
) -> None:
    session, boss = member.session(), admin.session()
    program = Program(member.api, member.api_token(session)["secret"])
    members = f"/organizations/{admin.organization_id}/members"

    listed = admin.request(boss, "GET", members).json()["items"]
    assert {(m["display_name"], m["role"], m["status"]) for m in listed} == {
        ("Sasha Admin", "org_admin", "active"),
        ("Morgan researcher", "researcher", "active"),
    }
    ended = admin.request(
        boss, "POST", f"{members}/{member.user_id}/sessions/end", {"revoke_api_tokens": True}
    )

    assert (ended.status_code, ended.json()["revoked_tokens"]) == (200, 1)
    assert member.status(session) == 401
    assert program.refusal() == "this API token was revoked"
    assert admin.status(boss) == 200
    (event,) = ended_events(owner_engine, member.user_id)
    assert event.actor_id == admin.user_id


@pytest.mark.parametrize("role", [role for role in Role if role is not Role.ORG_ADMIN])
def test_nobody_but_an_administrator_ends_the_sessions_of_others(
    owner_engine: Engine, admin: Person, role: Role
) -> None:
    person = colleague(admin, owner_engine, role)
    session, target = person.session(), admin.session()
    members = f"/organizations/{admin.organization_id}/members"

    assert person.request(session, "GET", members).status_code == 403
    path = f"{members}/{admin.user_id}/sessions/end"
    assert person.request(session, "POST", path, {}).status_code == 403
    assert admin.status(target) == 200


def test_an_administrator_cannot_reach_people_of_another_tenant(
    api: TestClient, owner_engine: Engine, app_engine: Engine, admin: Person, provider: FakeProvider
) -> None:
    subject = f"other-{uuid4().hex}"
    lab = provision_tenant(
        owner_engine,
        name="Other Lab",
        slug=f"other-{uuid4().hex[:10]}",
        organization_name="Other Lab",
        admin_subject=subject,
        admin_display_name="Robin Admin",
        admin_issuer=ISSUER,
    )
    other = Person(api, provider, subject, lab.admin_user_id, lab.tenant_id, lab.organization_id)
    session, boss = other.session(), admin.session()

    own = f"/organizations/{admin.organization_id}/members/{other.user_id}/sessions/end"
    theirs = f"/organizations/{other.organization_id}/members/{other.user_id}/sessions/end"
    assert admin.request(boss, "POST", own, {}).status_code == 404
    assert admin.request(boss, "POST", theirs, {}).status_code == 403
    # Not in the database either, whatever the API asks it for.
    with app_engine.begin() as connection:
        as_tenant(connection, admin.tenant_id)
        ended = connection.execute(
            text("SELECT end_user_sessions(:id)"), {"id": other.user_id}
        ).scalar_one()
    assert ended is None
    assert other.status(session) == 200


def test_the_runtime_role_can_end_sessions_and_not_restore_them(
    app_engine: Engine, admin: Person
) -> None:
    with app_engine.begin() as connection:
        as_tenant(connection, admin.tenant_id)
        with pytest.raises(DBAPIError, match="permission denied"):
            connection.execute(update(users).values(sessions_valid_from=None))


# ---------------------------------------------------------------- both kinds of token together
def test_an_api_token_works_beside_the_provider(admin: Person) -> None:
    program = Program(admin.api, admin.api_token(admin.session())["secret"])

    assert program.status() == 200
    assert program.request("POST", "/me/sessions/end", {}).status_code == 403


def test_an_api_token_never_reaches_the_check_of_provider_tokens(
    api: TestClient, admin: Person, monkeypatch: pytest.MonkeyPatch
) -> None:
    """And a provider's token never reaches the check of API tokens."""
    session = admin.session()
    good = admin.api_token(session)["secret"]
    asked: list[str] = []
    identity, authenticator = api.app.state.identity, api.app.state.api_token_authenticator  # type: ignore[attr-defined]
    check_provider, check_api_token = identity.authenticate_token, authenticator.authenticate

    def provider_check(token: str) -> Any:
        asked.append("provider")
        return check_provider(token)

    def api_token_check(token: str) -> Any:
        asked.append("api token")
        return check_api_token(token)

    monkeypatch.setattr(identity, "authenticate_token", provider_check)
    monkeypatch.setattr(authenticator, "authenticate", api_token_check)

    assert admin.status(good) == 200
    assert admin.status(good[:-1]) == 401
    assert admin.status("riat_" + session) == 401
    assert asked == ["api token"] * 3
    asked.clear()
    assert admin.status(session) == 200
    assert admin.status(session[:-4]) == 401
    assert asked == ["provider"] * 2
