"""API tokens for programs that act for a person (ADR-035, SEC-ID-4)."""

from collections.abc import Collection, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.identity.ports import ApiTokenDirectory
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission, authorize, permissions_in, require_person
from app.domain.identity.tokens import (
    AUDITED_REFUSALS,
    MAX_ACTIVE_TOKENS,
    MAX_OVERLAP_HOURS,
    ApiToken,
    ApiTokenRefusedError,
    NewSecret,
    TokenRefusal,
    TokenState,
    check,
    clean_name,
    clean_scopes,
    new_lookup_id,
    new_secret,
    read_token,
)

# How long lists still show a token that expired or was revoked.
_SHOW_ENDED = timedelta(days=90)
# A program that keeps using a dead token must not fill the audit trail.
_AUDIT_REFUSALS_EVERY = timedelta(hours=1)


class ApiTokenAuthenticator:
    """Turns a presented token into the principal it stands for."""

    def __init__(self, directory: ApiTokenDirectory, uow: UnitOfWorkFactory) -> None:
        self._directory = directory
        self._uow = uow

    def authenticate(self, credential: str) -> Principal:
        presented = read_token(credential)
        stored = self._directory.find(presented.lookup_id)
        if stored is None:
            raise ApiTokenRefusedError(TokenRefusal.UNKNOWN)
        refusal = check(presented, stored)
        if refusal in AUDITED_REFUSALS:
            with self._uow.begin(stored.tenant_id) as uow:
                if uow.access.note_refusal(stored.id, every=_AUDIT_REFUSALS_EVERY):
                    uow.activity.record(
                        actor=None,
                        action="api_token.refused",
                        object_type="api_token",
                        object_id=stored.id,
                        after={"reason": refusal.value},
                    )
        if refusal is not None or stored.principal is None:
            raise ApiTokenRefusedError(refusal or TokenRefusal.NO_ROLE)
        if not stored.use_is_noted:
            with self._uow.begin(stored.tenant_id) as uow:
                uow.access.note_use(stored.id)
        return stored.principal


@dataclass(frozen=True, slots=True)
class OrganizationTokens:
    enabled: bool
    tokens: list[ApiToken]


def record_revocation(uow: UnitOfWork, token: ApiToken, actor: Principal | None) -> None:
    uow.activity.record(
        actor=actor,
        action="api_token.revoked",
        object_type="api_token",
        object_id=token.id,
        workspace_id=token.workspace_id,
        after={"organization_id": str(token.organization_id), "user_id": str(token.user_id)},
    )


class ApiTokenService:
    """People manage their own tokens; administrators see and revoke those of their organization.

    Nobody but the person a token acts for ever receives its secret, so only they can make or
    rotate one.
    """

    def __init__(
        self, uow: UnitOfWorkFactory, *, max_lifetime_days: int, clock: Clock = utc_now
    ) -> None:
        self._uow = uow
        self._max_lifetime_days = max_lifetime_days
        self._clock = clock

    @property
    def max_lifetime_days(self) -> int:
        return self._max_lifetime_days

    # ----------------------------------------------------------------- one's own tokens
    def own(self, principal: Principal) -> list[ApiToken]:
        require_person(principal)
        with self._uow.begin(principal.tenant_id) as uow:
            return uow.access.list_tokens(
                ended_after=self._clock() - _SHOW_ENDED, user_id=principal.user_id
            )

    def create(
        self,
        principal: Principal,
        *,
        organization_id: UUID,
        name: str,
        scopes: Collection[Permission],
        lifetime_days: int,
        workspace_id: UUID | None = None,
    ) -> tuple[ApiToken, NewSecret]:
        require_person(principal)
        authorize(principal, organization_id, Permission.READ)
        held = permissions_in(principal, organization_id)
        now = self._clock()
        secret = new_secret(new_lookup_id())
        token = ApiToken(
            id=new_id(),
            tenant_id=principal.tenant_id,
            user_id=principal.user_id,
            owner_name=principal.display_name,
            organization_id=organization_id,
            workspace_id=workspace_id,
            name=clean_name(name),
            lookup_id=secret.lookup_id,
            scopes=clean_scopes(scopes, held),
            created_at=now,
            secret_created_at=now,
            expires_at=now + self._lifetime(lifetime_days),
        )
        with self._uow.begin(principal.tenant_id) as uow:
            self._require_enabled(uow, organization_id)
            if workspace_id is not None:
                workspace = uow.identity.get_workspace(workspace_id)
                if workspace is None or workspace.organization_id != organization_id:
                    raise NotFoundError("workspace", workspace_id)
            if uow.access.count_active_tokens(principal.user_id, now) >= MAX_ACTIVE_TOKENS:
                raise ConflictError(
                    f"you have {MAX_ACTIVE_TOKENS} active API tokens; revoke one you do not need"
                )
            uow.access.add_token(token, secret.digest)
            uow.activity.record(
                actor=principal,
                action="api_token.created",
                object_type="api_token",
                object_id=token.id,
                workspace_id=workspace_id,
                after={
                    "name": token.name,
                    "organization_id": str(organization_id),
                    "scopes": sorted(token.scopes),
                    "expires_at": token.expires_at.isoformat(),
                },
            )
        return token, secret

    def rotate(
        self, principal: Principal, token_id: UUID, *, overlap_hours: int, lifetime_days: int
    ) -> tuple[ApiToken, NewSecret]:
        """A new secret for the same token. The present one keeps working for the overlap, so a
        program can be changed without an interruption; one before that stops at once."""
        require_person(principal)
        if not 0 <= overlap_hours <= MAX_OVERLAP_HOURS:
            raise InvalidInputError(f"the overlap must be 0 to {MAX_OVERLAP_HOURS} hours")
        now = self._clock()
        expires_at = now + self._lifetime(lifetime_days)
        with self._uow.begin(principal.tenant_id) as uow:
            token = self._own_token(uow, principal, token_id)
            authorize(principal, token.organization_id, Permission.READ)
            self._require_enabled(uow, token.organization_id)
            if token.state(now) is not TokenState.ACTIVE:
                raise ConflictError("this API token has ended; create a new one")
            secret = new_secret(token.lookup_id)
            # The old secret never outlives the end it was given.
            previous_valid_until = min(now + timedelta(hours=overlap_hours), token.expires_at)
            if not uow.access.replace_secret(
                token_id,
                secret.digest,
                now=now,
                previous_valid_until=previous_valid_until,
                expires_at=expires_at,
            ):
                raise ConflictError("this API token has ended; create a new one")
            uow.activity.record(
                actor=principal,
                action="api_token.rotated",
                object_type="api_token",
                object_id=token_id,
                workspace_id=token.workspace_id,
                before={"expires_at": token.expires_at.isoformat()},
                after={
                    "expires_at": expires_at.isoformat(),
                    "previous_valid_until": previous_valid_until.isoformat(),
                },
            )
            return self._own_token(uow, principal, token_id), secret

    def revoke(self, principal: Principal, token_id: UUID) -> None:
        """Stop a token at once. Revoking it twice changes nothing."""
        require_person(principal)
        with self._uow.begin(principal.tenant_id) as uow:
            self._own_token(uow, principal, token_id)
            self._revoke(uow, principal, token_id)

    # -------------------------------------------------------- the organization's tokens
    def of_organization(self, principal: Principal, organization_id: UUID) -> OrganizationTokens:
        with administered(self._uow, principal, organization_id) as uow:
            return OrganizationTokens(
                enabled=uow.access.tokens_enabled(organization_id),
                tokens=uow.access.list_tokens(
                    ended_after=self._clock() - _SHOW_ENDED, organization_id=organization_id
                ),
            )

    def revoke_in_organization(
        self, principal: Principal, organization_id: UUID, token_id: UUID
    ) -> None:
        with administered(self._uow, principal, organization_id) as uow:
            token = uow.access.get_token(token_id)
            if token is None or token.organization_id != organization_id:
                raise NotFoundError("API token", token_id)
            self._revoke(uow, principal, token_id)

    def set_enabled(self, principal: Principal, organization_id: UUID, enabled: bool) -> None:
        """Turned off, no token of the organization works. Turned on again, those that were not
        revoked and have not expired work as before."""
        with administered(self._uow, principal, organization_id) as uow:
            before = uow.access.tokens_enabled(organization_id)
            if before == enabled:
                return
            uow.access.set_tokens_enabled(organization_id, enabled, updated_by=principal.user_id)
            uow.activity.record(
                actor=principal,
                action="organization.api_tokens_changed",
                object_type="organization",
                object_id=organization_id,
                before={"enabled": before},
                after={"enabled": enabled},
            )

    # ----------------------------------------------------------------------- shared steps
    def _lifetime(self, days: int) -> timedelta:
        if not 1 <= days <= self._max_lifetime_days:
            raise InvalidInputError(
                f"an API token must expire within 1 to {self._max_lifetime_days} days"
            )
        return timedelta(days=days)

    def _require_enabled(self, uow: UnitOfWork, organization_id: UUID) -> None:
        if not uow.access.tokens_enabled(organization_id):
            raise ConflictError("this organization does not allow API tokens")

    def _own_token(self, uow: UnitOfWork, principal: Principal, token_id: UUID) -> ApiToken:
        token = uow.access.get_token(token_id)
        if token is None or token.user_id != principal.user_id:
            raise NotFoundError("API token", token_id)
        return token

    def _revoke(self, uow: UnitOfWork, principal: Principal, token_id: UUID) -> None:
        for token in uow.access.revoke_tokens(
            now=self._clock(), revoked_by=principal.user_id, token_id=token_id
        ):
            record_revocation(uow, token, principal)


@contextmanager
def administered(
    factory: UnitOfWorkFactory, principal: Principal, organization_id: UUID
) -> Iterator[UnitOfWork]:
    """A unit of work for somebody who administers the access to an organization."""
    require_person(principal)
    authorize(principal, organization_id, Permission.MANAGE_ACCESS)
    with factory.begin(principal.tenant_id) as uow:
        yield uow
