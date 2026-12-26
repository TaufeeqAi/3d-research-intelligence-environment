"""API tokens against PostgreSQL (ADR-035, SEC-ID-4): scoped, expiring, revocable, rotated."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, delete, func, insert, text, update
from sqlalchemy.exc import DBAPIError

from app.core.config import Settings
from app.core.telemetry import configure_tracing
from app.domain.identity import tokens
from app.domain.identity.tokens import (
    MAX_ACTIVE_TOKENS,
    TokenRefusal,
    new_lookup_id,
    new_secret,
)
from app.domain.vocabulary import RecordStatus, Role
from app.infrastructure.postgres.provisioning import add_user
from app.infrastructure.postgres.tables.access import api_tokens
from app.infrastructure.postgres.tables.governance import outbox_events
from app.infrastructure.postgres.tables.identity import memberships, tenants, users, workspaces
from app.infrastructure.postgres.unit_of_work import PostgresApiTokenDirectory
from app.main import create_app
from tests.integration.access_lab import (
    WRITER,
    Program,
    events,
    everything_stored,
    expire,
    id_of,
    make_token,
    second_organization,
    shift,
    times_used,
)
from tests.integration.conftest import Api, Lab, TestDatabaseSettings, _lab, as_tenant
from tests.support.telemetry import captured


@pytest.fixture
def lab(client: TestClient, owner_engine: Engine) -> Lab:
    return _lab(client, owner_engine, "token")


def program(client: TestClient, made: dict[str, Any]) -> Program:
    return Program(client, made["secret"])


# ------------------------------------------------------------------------------------- use
def test_a_program_acts_for_its_person_within_its_scopes(client: TestClient, lab: Lab) -> None:
    reader = program(client, make_token(lab.researcher, lab.organization_id))
    writer = program(client, make_token(lab.researcher, lab.organization_id, WRITER))
    paper = {"title": "Example Video Predictor", "publication_type": "preprint"}

    me = reader.request("GET", "/me").json()
    assert me["display_name"] == "Token Researcher"
    assert [(r["role"], r["permissions"]) for r in me["roles"]] == [("researcher", ["read"])]
    assert reader.status(lab.base) == 200
    refused = reader.request("POST", f"{lab.base}/papers", paper)
    assert (refused.status_code, refused.json()["code"]) == (403, "permission_denied")
    assert writer.request("POST", f"{lab.base}/papers", paper).status_code == 201


def test_a_token_wins_over_the_development_header(client: TestClient, lab: Lab) -> None:
    """A request that carries a token is judged by the token alone."""
    made = make_token(lab.researcher, lab.organization_id)
    header = {"X-Dev-Subject": lab.admin.subject}

    signed_in = client.get(
        "/api/v1/me", headers={**header, "Authorization": f"Bearer {made['secret']}"}
    )
    broken = client.get(
        "/api/v1/me", headers={**header, "Authorization": f"Bearer {made['secret'][:-1]}"}
    )

    assert signed_in.json()["display_name"] == "Token Researcher"
    assert broken.status_code == 401


def test_the_text_of_a_token_is_stored_nowhere(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    rotated = lab.researcher.post(
        f"/api-tokens/{made['token']['id']}/rotate", {"expires_in_days": 5}, 200
    )
    assert program(client, rotated).status() == 200

    stored = everything_stored(owner_engine, lab.tenant_id)
    listed = str(lab.researcher.get("/api-tokens")) + str(
        lab.admin.get(f"/organizations/{lab.organization_id}/api-tokens")
    )

    for secret in (made["secret"], rotated["secret"]):
        prefix, lookup_id, hidden = secret.split("_")
        # The search finds what is there.
        assert lookup_id in stored
        assert f"{prefix}_{lookup_id}" in listed
        for place in (stored, listed):
            assert hidden not in place
            assert hidden[:20] not in place
    assert "secret_hash" not in listed


def test_the_answer_with_a_new_token_is_not_cached(client: TestClient, lab: Lab) -> None:
    response = lab.researcher.request(
        "POST",
        "/api-tokens",
        {
            "organization_id": str(lab.organization_id),
            "name": "nightly import",
            "scopes": ["read"],
            "expires_in_days": 1,
        },
    )

    assert response.status_code == 201
    assert response.headers["cache-control"] == "no-store"


def test_a_token_with_a_typing_error_is_refused_without_asking_the_database(
    test_database: TestDatabaseSettings, lab: Lab
) -> None:
    """This application has no database at all; a well-formed token shows that it would ask."""
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="CRITICAL",
        database_url="postgresql+psycopg://nobody:nothing@127.0.0.1:9/none?connect_timeout=1",
        vector_backend="memory",
    )
    secret = new_secret(new_lookup_id()).text
    # One letter for another: the form is right, so only the checksum can tell.
    mistyped = secret[:30] + ("x" if secret[30] != "x" else "y") + secret[31:]
    with TestClient(create_app(settings), raise_server_exceptions=False) as offline:
        assert Program(offline, secret).status() == 503
        assert Program(offline, mistyped).status() == 401
        assert Program(offline, secret[:-1] + "!").status() == 401
        assert Program(offline, secret.replace("riat_", "riat_0")).status() == 401


# ---------------------------------------------------------------------------------- the role
def test_the_present_role_counts_on_every_request(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    writer = program(client, make_token(lab.researcher, lab.organization_id, WRITER))
    paper = {"title": "Example Video Predictor", "publication_type": "preprint"}
    researcher = UUID(lab.researcher.get("/me")["user_id"])
    mine = memberships.c.user_id == researcher

    def become(role: Role) -> None:
        with owner_engine.begin() as connection:
            connection.execute(update(memberships).where(mine).values(role=role.value))

    assert writer.request("POST", f"{lab.base}/papers", paper).status_code == 201
    become(Role.VIEWER)
    assert writer.request("POST", f"{lab.base}/papers", paper).status_code == 403
    assert writer.status(lab.base) == 200
    # A better role later does not add to what the token was given.
    become(Role.ORG_ADMIN)
    me = writer.request("GET", "/me").json()
    assert me["roles"][0]["permissions"] == sorted(WRITER)
    with owner_engine.begin() as connection:
        connection.execute(delete(memberships).where(mine))
    assert writer.refusal() == "the API token is not valid"


def test_a_token_for_one_organization_gives_nothing_in_another(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    other = second_organization(owner_engine, lab, {id_of(lab.admin): "org_admin"})
    elsewhere = lab.admin.post("/workspaces", {"organization_id": str(other), "name": "Elsewhere"})
    token = program(client, make_token(lab.admin, lab.organization_id, WRITER))

    assert lab.admin.get(f"/workspaces/{elsewhere['id']}")["name"] == "Elsewhere"
    assert token.status(f"/workspaces/{elsewhere['id']}") == 404
    listed = token.request("GET", "/workspaces").json()["items"]
    assert [workspace["id"] for workspace in listed] == [str(lab.workspace_id)]
    assert len(token.request("GET", "/me").json()["roles"]) == 1


def test_a_token_for_one_workspace_reaches_no_other(client: TestClient, lab: Lab) -> None:
    second = lab.admin.post(
        "/workspaces", {"organization_id": str(lab.organization_id), "name": "Second"}
    )
    token = program(
        client,
        make_token(lab.researcher, lab.organization_id, WRITER, workspace_id=str(second["id"])),
    )

    assert token.status(f"/workspaces/{second['id']}") == 200
    hidden = token.request("GET", lab.base)
    assert hidden.status_code == 404
    assert hidden.json()["detail"] == f"workspace {lab.workspace_id} was not found"
    assert token.request("POST", f"{lab.base}/papers", {"title": "x"}).status_code in (404, 422)
    listed = token.request("GET", "/workspaces").json()["items"]
    assert [workspace["id"] for workspace in listed] == [second["id"]]


# ------------------------------------------------------------------ people, tenants, places
@pytest.mark.parametrize("status", [s for s in RecordStatus if s is not RecordStatus.ACTIVE])
@pytest.mark.parametrize("closed", ["user", "tenant", "workspace"])
def test_a_closed_account_tenant_or_workspace_stops_its_tokens_at_once(
    client: TestClient, owner_engine: Engine, lab: Lab, closed: str, status: RecordStatus
) -> None:
    anywhere = program(client, make_token(lab.researcher, lab.organization_id, WRITER))
    here = program(
        client,
        make_token(lab.researcher, lab.organization_id, WRITER, workspace_id=str(lab.workspace_id)),
    )
    assert (anywhere.status(lab.base), here.status(lab.base)) == (200, 200)
    table, row = {
        "user": (users, UUID(lab.researcher.get("/me")["user_id"])),
        "tenant": (tenants, lab.tenant_id),
        "workspace": (workspaces, lab.workspace_id),
    }[closed]

    with owner_engine.begin() as connection:
        connection.execute(update(table).where(table.c.id == row).values(status=status.value))

    assert here.refusal() == "the API token is not valid"
    if closed == "workspace":
        # The other token is still good, but not in there; its person can look around until the
        # workspace is gone.
        assert anywhere.status(lab.base) == 403
        assert anywhere.request("GET", "/workspaces").json()["items"] == []
        assert lab.researcher.get(lab.base)["status"] == status.value
    else:
        assert anywhere.refusal() == "the API token is not valid"


# ------------------------------------------------------------------------------ the end of it
def test_a_revoked_token_stops_at_once_and_for_good(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token_id = made["token"]["id"]
    token = program(client, made)
    assert token.status() == 200

    for _ in range(2):
        lab.researcher._checked(lab.researcher.request("DELETE", f"/api-tokens/{token_id}"), 204)

    assert token.refusal() == "this API token was revoked"
    assert lab.researcher.get("/api-tokens")["items"][0]["state"] == "revoked"
    assert len(events(owner_engine, lab, "api_token.revoked", token_id)) == 1
    again = lab.researcher.request("POST", f"/api-tokens/{token_id}/rotate", {"expires_in_days": 5})
    assert again.status_code == 409


def test_an_expired_token_is_refused_and_cannot_be_rotated(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    expire(owner_engine, made["token"]["id"])

    assert program(client, made).refusal() == "this API token has expired"
    assert lab.researcher.get("/api-tokens")["items"][0]["state"] == "expired"
    path = f"/api-tokens/{made['token']['id']}/rotate"
    assert lab.researcher.request("POST", path, {"expires_in_days": 5}).status_code == 409


def test_an_unknown_token_and_a_wrong_secret_get_the_same_answer(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token_id, lookup_id = made["token"]["id"], made["token"]["shown_as"].removeprefix("riat_")
    lab.researcher.request("DELETE", f"/api-tokens/{token_id}")

    unknown = Program(client, new_secret(new_lookup_id()).text).refusal()
    # Whoever knows only the public part does not learn that the token existed or was revoked,
    # and cannot fill the audit trail with it.
    assert Program(client, new_secret(lookup_id).text).refusal() == unknown
    assert events(owner_engine, lab, "api_token.refused") == []


# ------------------------------------------------------------------------------------ rotation
def rotate(lab: Lab, made: dict[str, Any], **fields: Any) -> dict[str, Any]:
    body = {"expires_in_days": 60, **fields}
    path = f"/api-tokens/{made['token']['id']}/rotate"
    return lab.researcher.post(path, body, 200)  # type: ignore[no-any-return]


def test_both_secrets_work_during_the_overlap_and_only_the_new_one_after_it(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    rotated = rotate(lab, made)
    old, new = program(client, made), program(client, rotated)

    until = datetime.fromisoformat(rotated["token"]["previous_valid_until"])
    secret_created = datetime.fromisoformat(rotated["token"]["secret_created_at"])
    assert until - secret_created == timedelta(hours=24)
    assert rotated["token"]["shown_as"] == made["token"]["shown_as"]
    assert rotated["token"]["expires_at"] > made["token"]["expires_at"]
    assert (old.status(), new.status()) == (200, 200)

    shift(owner_engine, made["token"]["id"], previous_valid_until=timedelta(hours=24))

    assert old.refusal() == "this API token was replaced by a new one"
    assert new.status() == 200


def test_without_an_overlap_the_old_secret_stops_at_once(client: TestClient, lab: Lab) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    rotated = rotate(lab, made, overlap_hours=0)

    assert program(client, made).refusal() == "this API token was replaced by a new one"
    assert program(client, rotated).status() == 200


def test_an_old_secret_never_outlives_the_end_it_was_given(client: TestClient, lab: Lab) -> None:
    made = make_token(lab.researcher, lab.organization_id, expires_in_days=1)
    rotated = rotate(lab, made, overlap_hours=7 * 24)

    assert rotated["token"]["previous_valid_until"] == made["token"]["expires_at"]


def test_rotating_twice_leaves_two_secrets_and_revoking_none(client: TestClient, lab: Lab) -> None:
    first = make_token(lab.researcher, lab.organization_id)
    second = rotate(lab, first)
    third = rotate(lab, first)
    programs = [program(client, made) for made in (first, second, third)]

    assert [p.status() for p in programs] == [401, 200, 200]
    # A secret from before the last two is no more than a wrong one.
    assert programs[0].refusal() == "the API token is not valid"

    lab.researcher.request("DELETE", f"/api-tokens/{first['token']['id']}")
    assert [p.status() for p in programs] == [401, 401, 401]


# ------------------------------------------------------------------- whose tokens they are
def test_nobody_else_reaches_a_token_through_their_own_list(client: TestClient, lab: Lab) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    path = f"/api-tokens/{made['token']['id']}"

    for person in (lab.viewer, lab.admin):
        assert person.get("/api-tokens")["items"] == []
        assert person.request("DELETE", path).status_code == 404
        assert person.request("POST", f"{path}/rotate", {"expires_in_days": 5}).status_code == 404
    assert program(client, made).status() == 200


def test_an_administrator_sees_and_revokes_the_tokens_of_the_organization(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token_id = made["token"]["id"]
    path = f"/organizations/{lab.organization_id}/api-tokens"

    listed = lab.admin.get(path)
    assert listed["enabled"] is True
    assert [(t["id"], t["owner_name"]) for t in listed["items"]] == [(token_id, "Token Researcher")]
    assert "secret" not in str(listed).replace("secret_created_at", "")
    for person in (lab.researcher, lab.reviewer, lab.viewer):
        assert person.request("GET", path).status_code == 403
        assert person.request("DELETE", f"{path}/{token_id}").status_code == 403

    assert lab.admin.request("DELETE", f"{path}/{token_id}").status_code == 204
    assert program(client, made).refusal() == "this API token was revoked"
    (event,) = events(owner_engine, lab, "api_token.revoked", token_id)
    assert str(event.actor_id) == lab.admin.get("/me")["user_id"]


def test_an_administrator_of_another_tenant_reaches_nothing(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    stranger = _lab(client, owner_engine, "stranger")
    token_id = made["token"]["id"]

    own = f"/organizations/{stranger.organization_id}/api-tokens"
    assert stranger.admin.get(own)["items"] == []
    assert stranger.admin.request("DELETE", f"{own}/{token_id}").status_code == 404
    foreign = f"/organizations/{lab.organization_id}"
    assert stranger.admin.request("GET", f"{foreign}/api-tokens").status_code == 403
    assert stranger.admin.request("DELETE", f"{foreign}/api-tokens/{token_id}").status_code == 403
    assert program(client, made).status() == 200


def test_an_administrator_of_another_organization_of_the_tenant_reaches_only_their_own(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    """Row-level security lets the rows of a whole tenant through, so only these checks help."""
    sister, researcher = lab.viewer, id_of(lab.researcher)
    second = second_organization(
        owner_engine, lab, {id_of(sister): "org_admin", researcher: "researcher"}
    )
    here = make_token(lab.researcher, lab.organization_id)
    there = make_token(lab.researcher, second)
    path = f"/organizations/{second}"

    assert [t["id"] for t in sister.get(f"{path}/api-tokens")["items"]] == [there["token"]["id"]]
    refused = sister.request("DELETE", f"{path}/api-tokens/{here['token']['id']}")
    assert refused.status_code == 404
    assert program(client, here).status() == 200

    end = "sessions/end"
    ended = sister.request(
        "POST", f"{path}/members/{researcher}/{end}", {"revoke_api_tokens": True}
    )
    assert ended.json()["revoked_tokens"] == 1
    assert program(client, there).refusal() == "this API token was revoked"
    assert program(client, here).status() == 200
    reviewer = id_of(lab.reviewer)
    assert sister.request("POST", f"{path}/members/{reviewer}/{end}", {}).status_code == 404


def test_an_organization_can_turn_tokens_off(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token = program(client, made)
    path = f"/organizations/{lab.organization_id}/api-token-settings"
    assert lab.researcher.request("PUT", path, {"enabled": False}).status_code == 403

    for _ in range(2):
        assert lab.admin.request("PUT", path, {"enabled": False}).status_code == 204

    assert token.refusal() == "this organization does not allow API tokens"
    body = {
        "organization_id": str(lab.organization_id),
        "name": "x",
        "scopes": ["read"],
        "expires_in_days": 5,
    }
    assert lab.researcher.request("POST", "/api-tokens", body).status_code == 409
    rotation = f"/api-tokens/{made['token']['id']}/rotate"
    assert lab.researcher.request("POST", rotation, {"expires_in_days": 5}).status_code == 409
    listed = lab.admin.get(f"/organizations/{lab.organization_id}/api-tokens")
    assert listed["enabled"] is False
    assert len(events(owner_engine, lab, "organization.api_tokens_changed")) == 1

    assert lab.admin.request("PUT", path, {"enabled": True}).status_code == 204
    assert token.status() == 200


# ---------------------------------------------------------------------------- new tokens
@pytest.mark.parametrize(
    ("changes", "status", "detail"),
    [
        ({"scopes": ["read", "write_claims"]}, 422, "your role does not allow: write_claims"),
        ({"scopes": ["manage_access"]}, 422, "can never have: manage_access"),
        ({"scopes": ["review"]}, 422, "can never have: review"),
        ({"scopes": []}, 422, ""),
        ({"expires_in_days": 91}, 422, "within 1 to 90 days"),
        ({"expires_in_days": 0}, 422, ""),
        ({"expires_in_days": None}, 422, ""),
        ({"name": "  "}, 422, "name must not be empty"),
        ({"organization_id": str(uuid4())}, 403, ""),
        ({"workspace_id": str(uuid4())}, 404, "workspace"),
    ],
)
def test_a_token_that_must_not_be_is_not_made(
    lab: Lab, changes: dict[str, Any], status: int, detail: str
) -> None:
    body = {
        "organization_id": str(lab.organization_id),
        "name": "nightly import",
        "scopes": ["read"],
        "expires_in_days": 30,
        **changes,
    }
    response = lab.viewer.request("POST", "/api-tokens", body)

    assert response.status_code == status, response.text
    assert detail in str(response.json()["detail"])
    assert lab.viewer.get("/api-tokens")["items"] == []


def test_somebody_without_a_role_that_reads_gets_no_token(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    subject = f"{lab.slug}-operator"
    add_user(
        owner_engine,
        tenant_id=lab.tenant_id,
        organization_id=lab.organization_id,
        subject=subject,
        display_name="Token Operator",
        role=Role.SYSTEM_OPERATOR,
    )
    body = {
        "organization_id": str(lab.organization_id),
        "name": "x",
        "scopes": ["read"],
        "expires_in_days": 5,
    }

    assert Api(client, subject).request("POST", "/api-tokens", body).status_code == 403


def test_the_number_of_active_tokens_is_limited(owner_engine: Engine, lab: Lab) -> None:
    made = [make_token(lab.viewer, lab.organization_id) for _ in range(MAX_ACTIVE_TOKENS)]
    body = {
        "organization_id": str(lab.organization_id),
        "name": "one more",
        "scopes": ["read"],
        "expires_in_days": 5,
    }

    assert lab.viewer.request("POST", "/api-tokens", body).status_code == 409
    lab.viewer.request("DELETE", f"/api-tokens/{made[0]['token']['id']}")
    assert lab.viewer.request("POST", "/api-tokens", body).status_code == 201


# ------------------------------------------------------------------------- what is written down
def test_the_last_use_is_noted_at_most_once_a_minute(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token_id, token = made["token"]["id"], program(client, made)
    assert times_used(owner_engine, token_id).last_used_at is None

    token.status()
    first = times_used(owner_engine, token_id)
    assert first.now - first.last_used_at < timedelta(seconds=30)
    token.status()
    assert times_used(owner_engine, token_id).last_used_at == first.last_used_at

    shift(owner_engine, token_id, last_used_at=timedelta(seconds=61))
    token.status()
    assert times_used(owner_engine, token_id).last_used_at > first.last_used_at


def test_the_use_of_a_dead_token_reaches_the_audit_trail_once_an_hour(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    token_id, token = made["token"]["id"], program(client, made)
    lab.researcher.request("DELETE", f"/api-tokens/{token_id}")

    for _ in range(3):
        token.refusal()
    (event,) = events(owner_engine, lab, "api_token.refused", token_id)
    assert (event.actor_kind, event.after_summary) == ("system", {"reason": "revoked"})

    shift(owner_engine, token_id, last_refused_at=timedelta(minutes=61))
    token.refusal()
    assert len(events(owner_engine, lab, "api_token.refused", token_id)) == 2


def test_the_audit_trail_tells_a_person_from_a_program(
    client: TestClient, owner_engine: Engine, lab: Lab
) -> None:
    made = make_token(lab.researcher, lab.organization_id, WRITER)
    by_program = program(client, made).request("POST", f"{lab.base}/projects", {"name": "By token"})
    by_person = lab.researcher.post(f"{lab.base}/projects", {"name": "By hand"})

    (automatic,) = events(owner_engine, lab, "project.created", by_program.json()["id"])
    (manual,) = events(owner_engine, lab, "project.created", by_person["id"])
    assert automatic.actor_id == manual.actor_id
    assert str(automatic.api_token_id) == made["token"]["id"]
    assert manual.api_token_id is None
    (created,) = events(owner_engine, lab, "api_token.created", made["token"]["id"])
    assert created.after_summary["scopes"] == sorted(WRITER)


def test_tokens_stay_out_of_logs_traces_answers_and_events(
    test_database: TestDatabaseSettings, owner_engine: Engine, lab: Lab
) -> None:
    """Every way a token can come in: made, used, mistyped, refused; with every logger open."""
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="DEBUG",
        database_url=str(test_database.app_database_url),
        vector_backend="memory",
    )
    app = create_app(settings)
    with (
        TestClient(app, raise_server_exceptions=False) as client,
        captured(configure_tracing(settings)) as telemetry,
    ):
        headers = {"X-Dev-Subject": lab.researcher.subject}
        body = {
            "organization_id": str(lab.organization_id),
            "name": "nightly import",
            "scopes": ["read"],
            "expires_in_days": 5,
        }
        made = client.post("/api/v1/api-tokens", json=body, headers=headers).json()
        path = f"/api/v1/api-tokens/{made['token']['id']}"
        rotated = client.post(
            f"{path}/rotate", json={"expires_in_days": 5, "overlap_hours": 0}, headers=headers
        ).json()
        answers = [
            Program(client, rotated["secret"]).request("GET", "/me").text,
            Program(client, rotated["secret"]).request("POST", f"{lab.base}/papers", {}).text,
            Program(client, made["secret"]).request("GET", "/me").text,
            Program(client, rotated["secret"][:-1] + "0").request("GET", "/me").text,
        ]
        client.delete(path, headers=headers)
        answers.append(Program(client, rotated["secret"]).request("GET", "/me").text)
        sent = telemetry.everything()
        refusals = [r["reason"] for r in telemetry.records_of("app.api.sign_in")]

    assert refusals == ["rotated", "malformed", "revoked"]
    with owner_engine.connect() as connection:
        payloads = str(
            connection.execute(
                outbox_events.select().where(outbox_events.c.tenant_id == lab.tenant_id)
            ).all()
        )
    for secret in (made["secret"], rotated["secret"]):
        hidden = secret.split("_")[2]
        for place in (sent, payloads, *answers):
            assert hidden[:20] not in place


# --------------------------------------------------------------------- what the database keeps
def rewrite(engine: Engine, lab: Lab, token_id: str, change: str) -> None:
    """What a flaw in the API could try with the rights of the API."""
    with engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        connection.execute(
            text(f"UPDATE api_tokens SET {change} WHERE id = :id"),  # noqa: S608 - constants
            {"id": token_id},
        )


@pytest.mark.parametrize(
    "change",
    [
        "scopes = ARRAY['read', 'write_claims']",
        "workspace_id = NULL",
        "user_id = (SELECT u.id FROM users u WHERE u.id <> user_id LIMIT 1)",
        "lookup_id = 'aaaaaaaaaaaaaaaa'",
    ],
)
def test_what_a_token_is_for_cannot_be_changed(app_engine: Engine, lab: Lab, change: str) -> None:
    made = make_token(lab.researcher, lab.organization_id, workspace_id=str(lab.workspace_id))

    with pytest.raises(DBAPIError, match="cannot change"):
        rewrite(app_engine, lab, made["token"]["id"], change)


@pytest.mark.parametrize(
    "change",
    [
        "revoked_at = NULL, revoked_by = NULL",
        "secret_hash = repeat('a', 64)",
        "expires_at = expires_at + interval '1 day'",
    ],
)
def test_a_revoked_token_cannot_be_brought_back(app_engine: Engine, lab: Lab, change: str) -> None:
    made = make_token(lab.researcher, lab.organization_id)
    lab.researcher.request("DELETE", f"/api-tokens/{made['token']['id']}")

    with pytest.raises(DBAPIError, match="immutable"):
        rewrite(app_engine, lab, made["token"]["id"], change)


def test_the_database_refuses_scopes_and_lifetimes_no_token_may_have(
    app_engine: Engine, lab: Lab
) -> None:
    owner = UUID(lab.researcher.get("/me")["user_id"])

    def add(scopes: list[str], days: int) -> None:
        with app_engine.begin() as connection:
            as_tenant(connection, lab.tenant_id)
            connection.execute(
                insert(api_tokens).values(
                    tenant_id=lab.tenant_id,
                    user_id=owner,
                    organization_id=lab.organization_id,
                    name="x",
                    lookup_id=uuid4().hex[:16],
                    secret_hash="a" * 64,
                    scopes=scopes,
                    secret_created_at=func.now(),
                    expires_at=func.now() + timedelta(days=days),
                )
            )

    add(["read"], 366)
    for scopes, days in (
        (["read", "manage_access"], 1),
        ([], 1),
        (["read"], 367),
        (["read"], -1),
    ):
        with pytest.raises(DBAPIError, match="ck_api_tokens"):
            add(scopes, days)


def test_the_stored_hash_does_not_open_another_record(
    owner_engine: Engine, app_engine: Engine, lab: Lab
) -> None:
    """Somebody who can write to the table cannot give one token's secret to another."""
    mine = make_token(lab.viewer, lab.organization_id)
    other = make_token(lab.admin, lab.organization_id, WRITER)
    with owner_engine.begin() as connection:
        copied = connection.execute(
            text("SELECT secret_hash FROM api_tokens WHERE id = :id"), {"id": mine["token"]["id"]}
        ).scalar_one()
        connection.execute(
            update(api_tokens)
            .where(api_tokens.c.id == UUID(other["token"]["id"]))
            .values(secret_hash=copied)
        )
    lookup = other["token"]["shown_as"].removeprefix("riat_")
    found = PostgresApiTokenDirectory(app_engine).find(lookup)
    assert found is not None
    # The secret of the first token under the lookup id of the second is a third token, with a
    # hash of its own.
    body = f"riat_{lookup}_{mine['secret'].split('_')[2][: tokens.SECRET_LENGTH]}"
    presented = tokens.read_token(body + tokens._checksum(body))
    assert presented.lookup_id == lookup
    assert tokens.check(presented, found) is TokenRefusal.UNKNOWN
