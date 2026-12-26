"""API tokens and the end of sessions (ADR-035)."""

from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Row, Select, and_, func, or_, select, text, update
from sqlalchemy.dialects.postgresql import insert

from app.application.identity.ports import OrganizationMember
from app.domain.common.ids import new_id
from app.domain.identity.policy import Permission
from app.domain.identity.tokens import ApiToken
from app.domain.vocabulary import RecordStatus, Role
from app.infrastructure.postgres.tables.access import api_token_settings, api_tokens
from app.infrastructure.postgres.tables.identity import memberships, users

_NOTE_USE_EVERY = timedelta(minutes=1)
_T = api_tokens.c
# Everything but the hashes: only resolve_api_token hands those out.
_METADATA = [c for c in _T if c.name not in ("secret_hash", "previous_secret_hash")]


def _token(row: Row[Any]) -> ApiToken:
    return ApiToken(
        id=row.id,
        tenant_id=row.tenant_id,
        user_id=row.user_id,
        owner_name=row.owner_name,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
        name=row.name,
        lookup_id=row.lookup_id,
        scopes=frozenset(Permission(scope) for scope in row.scopes),
        created_at=row.created_at,
        secret_created_at=row.secret_created_at,
        expires_at=row.expires_at,
        previous_valid_until=row.previous_valid_until,
        last_used_at=row.last_used_at,
        revoked_at=row.revoked_at,
        revoked_by=row.revoked_by,
    )


class PostgresAccessRepository:
    def __init__(self, connection: Connection, tenant_id: UUID) -> None:
        self._connection = connection
        self._tenant_id = tenant_id
        self._own = _T.tenant_id == tenant_id
        self._select: Select[Any] = select(
            *_METADATA, users.c.display_name.label("owner_name")
        ).join(users, and_(users.c.tenant_id == _T.tenant_id, users.c.id == _T.user_id))

    # ------------------------------------------------------------------- tokens
    def add_token(self, token: ApiToken, digest: str) -> None:
        self._connection.execute(
            insert(api_tokens).values(
                id=token.id,
                tenant_id=token.tenant_id,
                user_id=token.user_id,
                organization_id=token.organization_id,
                workspace_id=token.workspace_id,
                name=token.name,
                lookup_id=token.lookup_id,
                secret_hash=digest,
                scopes=sorted(scope.value for scope in token.scopes),
                secret_created_at=token.secret_created_at,
                expires_at=token.expires_at,
                created_at=token.created_at,
                created_by=token.user_id,
            )
        )

    def get_token(self, token_id: UUID) -> ApiToken | None:
        row = self._connection.execute(
            self._select.where(self._own, _T.id == token_id)
        ).one_or_none()
        return _token(row) if row else None

    def list_tokens(
        self,
        *,
        ended_after: datetime,
        user_id: UUID | None = None,
        organization_id: UUID | None = None,
    ) -> list[ApiToken]:
        query = self._select.where(
            self._own,
            _T.expires_at > ended_after,
            or_(_T.revoked_at.is_(None), _T.revoked_at > ended_after),
        ).order_by(_T.created_at.desc(), _T.id.desc())
        if user_id is not None:
            query = query.where(_T.user_id == user_id)
        if organization_id is not None:
            query = query.where(_T.organization_id == organization_id)
        return [_token(row) for row in self._connection.execute(query)]

    def count_active_tokens(self, user_id: UUID, now: datetime) -> int:
        return self._connection.execute(
            select(func.count())
            .select_from(api_tokens)
            .where(
                self._own,
                _T.user_id == user_id,
                _T.revoked_at.is_(None),
                _T.expires_at > now,
            )
        ).scalar_one()

    def replace_secret(
        self,
        token_id: UUID,
        digest: str,
        *,
        now: datetime,
        previous_valid_until: datetime,
        expires_at: datetime,
    ) -> bool:
        result = self._connection.execute(
            update(api_tokens)
            .where(self._own, _T.id == token_id, _T.revoked_at.is_(None), _T.expires_at > now)
            .values(
                previous_secret_hash=_T.secret_hash,
                previous_valid_until=previous_valid_until,
                secret_hash=digest,
                secret_created_at=now,
                expires_at=expires_at,
            )
        )
        return result.rowcount == 1

    def revoke_tokens(
        self,
        *,
        now: datetime,
        revoked_by: UUID | None,
        token_id: UUID | None = None,
        user_id: UUID | None = None,
        organization_id: UUID | None = None,
    ) -> list[ApiToken]:
        wanted = [self._own, _T.revoked_at.is_(None)]
        for column, value in (
            (_T.id, token_id),
            (_T.user_id, user_id),
            (_T.organization_id, organization_id),
        ):
            if value is not None:
                wanted.append(column == value)
        revoked = self._connection.execute(
            update(api_tokens)
            .where(*wanted)
            .values(revoked_at=now, revoked_by=revoked_by)
            .returning(_T.id)
        ).scalars()
        rows = self._connection.execute(
            self._select.where(self._own, _T.id.in_(revoked.all())).order_by(_T.id)
        )
        return [_token(row) for row in rows]

    def note_use(self, token_id: UUID) -> None:
        self._connection.execute(
            update(api_tokens)
            .where(
                self._own,
                _T.id == token_id,
                or_(_T.last_used_at.is_(None), _T.last_used_at <= func.now() - _NOTE_USE_EVERY),
            )
            .values(last_used_at=func.now())
        )

    def note_refusal(self, token_id: UUID, *, every: timedelta) -> bool:
        result = self._connection.execute(
            update(api_tokens)
            .where(
                self._own,
                _T.id == token_id,
                or_(_T.last_refused_at.is_(None), _T.last_refused_at <= func.now() - every),
            )
            .values(last_refused_at=func.now())
        )
        return result.rowcount == 1

    # ----------------------------------------------------------------- settings
    def tokens_enabled(self, organization_id: UUID) -> bool:
        enabled = self._connection.execute(
            select(api_token_settings.c.tokens_enabled).where(
                api_token_settings.c.tenant_id == self._tenant_id,
                api_token_settings.c.organization_id == organization_id,
            )
        ).scalar_one_or_none()
        return enabled is not False

    def set_tokens_enabled(self, organization_id: UUID, enabled: bool, *, updated_by: UUID) -> None:
        self._connection.execute(
            insert(api_token_settings)
            .values(
                id=new_id(),
                tenant_id=self._tenant_id,
                organization_id=organization_id,
                tokens_enabled=enabled,
                created_by=updated_by,
            )
            .on_conflict_do_update(
                constraint="uq_api_token_settings_organization", set_={"tokens_enabled": enabled}
            )
        )

    # ----------------------------------------------------------------- sessions
    def members(self, organization_id: UUID) -> list[OrganizationMember]:
        rows = self._connection.execute(
            select(
                users.c.id,
                users.c.display_name,
                users.c.status,
                users.c.sessions_valid_from,
                memberships.c.role,
            )
            .join(
                memberships,
                and_(
                    memberships.c.tenant_id == users.c.tenant_id,
                    memberships.c.user_id == users.c.id,
                ),
            )
            .where(
                users.c.tenant_id == self._tenant_id,
                memberships.c.organization_id == organization_id,
            )
            .order_by(users.c.display_name, users.c.id)
        )
        return [
            OrganizationMember(
                user_id=row.id,
                display_name=row.display_name,
                role=Role(row.role),
                status=RecordStatus(row.status),
                sessions_valid_from=row.sessions_valid_from,
            )
            for row in rows
        ]

    def end_sessions(self, user_id: UUID) -> datetime | None:
        # The runtime role may not write users; this function moves the one time, for the
        # tenant of the transaction.
        ended: datetime | None = self._connection.execute(
            text("SELECT end_user_sessions(:user_id)"), {"user_id": user_id}
        ).scalar_one()
        return ended
