"""Helpers of the tests about API tokens and sessions (ADR-035)."""

from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, func, select, text, update

from app.infrastructure.postgres.tables.access import api_tokens
from app.infrastructure.postgres.tables.governance import audit_events
from app.infrastructure.postgres.tables.identity import memberships, organizations
from tests.integration.conftest import Api, Lab

READER = ("read",)
WRITER = ("read", "write_library", "write_claims", "manage_projects")


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def make_token(
    api: Api, organization_id: UUID, scopes: tuple[str, ...] = READER, **fields: Any
) -> dict[str, Any]:
    """Create a token as a person would; returns {"token": ..., "secret": ...}."""
    body = {
        "organization_id": str(organization_id),
        "name": "nightly import",
        "scopes": list(scopes),
        "expires_in_days": 30,
        **fields,
    }
    return api.post("/api-tokens", body)  # type: ignore[no-any-return]


def second_organization(engine: Engine, lab: Lab, roles: dict[UUID, str]) -> UUID:
    """Another organization in the tenant of the lab, where row-level security does not help."""
    organization = uuid4()
    with engine.begin() as connection:
        connection.execute(
            organizations.insert().values(id=organization, tenant_id=lab.tenant_id, name="Second")
        )
        for user_id, role in roles.items():
            connection.execute(
                memberships.insert().values(
                    tenant_id=lab.tenant_id,
                    user_id=user_id,
                    organization_id=organization,
                    role=role,
                )
            )
    return organization


def id_of(api: Api) -> UUID:
    return UUID(api.get("/me")["user_id"])


class Program:
    """A program that knows nothing but its token."""

    def __init__(self, client: TestClient, token: str) -> None:
        self._client = client
        self.token = token

    def request(self, method: str, path: str, json: Any = None) -> Response:
        return self._client.request(method, f"/api/v1{path}", json=json, headers=bearer(self.token))

    def status(self, path: str = "/me") -> int:
        return self.request("GET", path).status_code

    def refusal(self) -> str:
        """Why the token is refused, as its holder is told."""
        response = self.request("GET", "/me")
        assert response.status_code == 401, response.text
        assert response.headers["www-authenticate"].endswith('error="invalid_token"')
        return str(response.json()["detail"])


def shift(engine: Engine, token_id: str, **columns: timedelta) -> None:
    """Move times of a token back, as if that much time had passed."""
    with engine.begin() as connection:
        connection.execute(
            update(api_tokens)
            .where(api_tokens.c.id == UUID(token_id))
            .values({name: api_tokens.c[name] - back for name, back in columns.items()})
        )


def expire(engine: Engine, token_id: str) -> None:
    shift(engine, token_id, expires_at=timedelta(days=31), secret_created_at=timedelta(days=31))


def events(engine: Engine, lab: Lab, action: str, object_id: str | None = None) -> list[Any]:
    query = select(audit_events).where(
        audit_events.c.tenant_id == lab.tenant_id, audit_events.c.action == action
    )
    if object_id is not None:
        query = query.where(audit_events.c.object_id == UUID(object_id))
    with engine.connect() as connection:
        return list(connection.execute(query.order_by(audit_events.c.id)))


def everything_stored(engine: Engine, tenant_id: UUID) -> str:
    """Every row of the tenant in every table that has a tenant, as one text."""
    with engine.connect() as connection:
        tables = connection.execute(
            text(
                "SELECT table_name FROM information_schema.columns "
                "WHERE table_schema = 'public' AND column_name = 'tenant_id' ORDER BY 1"
            )
        ).scalars()
        return "\n".join(
            row
            for table in tables.all()
            for row in connection.execute(
                text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE tenant_id = :tenant"),  # noqa: S608
                {"tenant": tenant_id},
            ).scalars()
        )


def times_used(engine: Engine, token_id: str) -> Any:
    with engine.connect() as connection:
        return connection.execute(
            select(api_tokens.c.last_used_at, func.now().label("now")).where(
                api_tokens.c.id == UUID(token_id)
            )
        ).one()
