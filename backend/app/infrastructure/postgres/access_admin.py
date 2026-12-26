"""Operator tooling: close and open accounts, end sessions, and revoke all access (ADR-035).

Like provisioning, these functions need the connection that owns the schema: the application role
may end the sessions of a person, but not change who exists or whether an account is active.
Everything is audited as an action of the system.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import Connection, Engine, func, select, update

from app.domain.common.errors import NotFoundError
from app.domain.identity.tokens import ApiToken
from app.domain.vocabulary import RecordStatus
from app.infrastructure.postgres.repositories.access import PostgresAccessRepository
from app.infrastructure.postgres.tables.access import api_tokens
from app.infrastructure.postgres.tables.identity import tenants, users
from app.infrastructure.postgres.unit_of_work import PostgresActivityLog

# Never back, whatever the clock of the machine says.
_NOW = func.greatest(users.c.sessions_valid_from, func.clock_timestamp())


@dataclass(frozen=True, slots=True)
class AccountChange:
    tenant_id: UUID
    user_id: UUID
    status: RecordStatus
    sessions_valid_from: datetime
    revoked_api_tokens: int


@dataclass(frozen=True, slots=True)
class RevokedAccess:
    """What was, or in a dry run would be, ended for one tenant."""

    tenant_id: UUID
    people: int
    api_tokens: int


class _Tenant:
    """One transaction that works for one tenant."""

    def __init__(self, connection: Connection, tenant_id: UUID) -> None:
        self._id = tenant_id
        self.access = PostgresAccessRepository(connection, tenant_id)
        self.activity = PostgresActivityLog(connection, tenant_id)

    def revoke_tokens(self, user_id: UUID | None = None) -> int:
        revoked = self.access.revoke_tokens(now=datetime.now(UTC), revoked_by=None, user_id=user_id)
        for token in revoked:
            self._record(token)
        return len(revoked)

    def _record(self, token: ApiToken) -> None:
        self.activity.record(
            actor=None,
            action="api_token.revoked",
            object_type="api_token",
            object_id=token.id,
            workspace_id=token.workspace_id,
            after={"organization_id": str(token.organization_id), "user_id": str(token.user_id)},
        )


@contextmanager
def _tenant(engine: Engine, tenant_id: UUID) -> Iterator[tuple[Connection, _Tenant]]:
    with engine.begin() as connection:
        connection.execute(select(func.set_config("app.tenant_id", str(tenant_id), True)))
        yield connection, _Tenant(connection, tenant_id)


def change_account(
    engine: Engine,
    *,
    issuer: str,
    subject: str,
    status: RecordStatus | None,
    revoke_api_tokens: bool,
    action: str,
) -> AccountChange:
    """End the sessions of an account and, if asked, set its status and revoke its API tokens."""
    with engine.connect() as connection:
        found = connection.execute(
            select(users.c.id, users.c.tenant_id, users.c.status).where(
                users.c.issuer == issuer, users.c.external_subject == subject
            )
        ).one_or_none()
    if found is None:
        raise NotFoundError("user", f"'{subject}' of issuer '{issuer}'")
    with _tenant(engine, found.tenant_id) as (connection, tenant):
        changed = connection.execute(
            update(users)
            .where(users.c.id == found.id)
            .values(
                sessions_valid_from=_NOW,
                **({"status": status.value} if status is not None else {}),
            )
            .returning(users.c.status, users.c.sessions_valid_from)
        ).one()
        revoked = tenant.revoke_tokens(found.id) if revoke_api_tokens else 0
        tenant.activity.record(
            actor=None,
            action=action,
            object_type="user",
            object_id=found.id,
            before={"status": found.status},
            after={
                "status": changed.status,
                "valid_from": changed.sessions_valid_from.isoformat(),
                "revoked_api_tokens": revoked,
            },
        )
    return AccountChange(
        found.tenant_id,
        found.id,
        RecordStatus(changed.status),
        changed.sessions_valid_from,
        revoked,
    )


def disable_user(engine: Engine, *, issuer: str, subject: str) -> AccountChange:
    """Close an account at once: no sign-in, no session, no API token. The tokens do not come
    back when the account is opened again."""
    return change_account(
        engine,
        issuer=issuer,
        subject=subject,
        status=RecordStatus.SUSPENDED,
        revoke_api_tokens=True,
        action="user.disabled",
    )


def enable_user(engine: Engine, *, issuer: str, subject: str) -> AccountChange:
    """Open an account again. The person signs in anew: a session from before stays ended."""
    return change_account(
        engine,
        issuer=issuer,
        subject=subject,
        status=RecordStatus.ACTIVE,
        revoke_api_tokens=False,
        action="user.enabled",
    )


def end_sessions(
    engine: Engine, *, issuer: str, subject: str, revoke_api_tokens: bool
) -> AccountChange:
    return change_account(
        engine,
        issuer=issuer,
        subject=subject,
        status=None,
        revoke_api_tokens=revoke_api_tokens,
        action="user.sessions_ended",
    )


def revoke_all_access(
    engine: Engine, *, tenant_id: UUID | None = None, dry_run: bool = False
) -> Iterator[RevokedAccess]:
    """End every session and revoke every API token, of one tenant or of all.

    For after a restore. A backup knows nothing of what was ended after it was made, so tokens
    that were revoked and sessions that were ended since would work again.
    """
    with engine.connect() as connection:
        query = select(tenants.c.id).order_by(tenants.c.id)
        if tenant_id is not None:
            query = query.where(tenants.c.id == tenant_id)
        found = connection.execute(query).scalars().all()
    if tenant_id is not None and not found:
        raise NotFoundError("tenant", tenant_id)
    for tenant in found:
        yield _count_access(engine, tenant) if dry_run else _revoke_access(engine, tenant)


def _count_access(engine: Engine, tenant_id: UUID) -> RevokedAccess:
    with engine.connect() as connection:
        people = connection.execute(
            select(func.count()).select_from(users).where(users.c.tenant_id == tenant_id)
        ).scalar_one()
        tokens = connection.execute(
            select(func.count())
            .select_from(api_tokens)
            .where(api_tokens.c.tenant_id == tenant_id, api_tokens.c.revoked_at.is_(None))
        ).scalar_one()
    return RevokedAccess(tenant_id, people, tokens)


def _revoke_access(engine: Engine, tenant_id: UUID) -> RevokedAccess:
    with _tenant(engine, tenant_id) as (connection, tenant):
        people = connection.execute(
            update(users).where(users.c.tenant_id == tenant_id).values(sessions_valid_from=_NOW)
        ).rowcount
        revoked = tenant.revoke_tokens()
        tenant.activity.record(
            actor=None,
            action="tenant.access_revoked",
            object_type="tenant",
            object_id=tenant_id,
            after={"people": people, "api_tokens": revoked},
        )
    return RevokedAccess(tenant_id, people, revoked)
