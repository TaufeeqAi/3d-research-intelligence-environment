"""Ending the sessions of a person before their access tokens expire (ADR-035, SEC-ID-5).

An access token of the identity provider is valid until it expires, and the provider does not
tell this server when somebody signs out. The server therefore keeps one time per person: nothing
they signed in with before it counts any more. It is read with the person on every request.
"""

from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.identity.api_tokens import administered, record_revocation
from app.application.identity.ports import OrganizationMember
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import NotFoundError
from app.domain.identity.models import Principal
from app.domain.identity.policy import require_person


@dataclass(frozen=True, slots=True)
class EndedSessions:
    # Whoever signs in after this is signed in.
    valid_from: datetime
    revoked_tokens: int


class SessionService:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._clock = clock

    def end_own(self, principal: Principal, *, revoke_api_tokens: bool) -> EndedSessions:
        """Sign the caller out everywhere, here too."""
        require_person(principal)
        with self._uow.begin(principal.tenant_id) as uow:
            return self._end(uow, principal, principal.user_id, None, revoke_api_tokens)

    def members(self, principal: Principal, organization_id: UUID) -> list[OrganizationMember]:
        with administered(self._uow, principal, organization_id) as uow:
            return uow.access.members(organization_id)

    def end_for(
        self,
        principal: Principal,
        organization_id: UUID,
        user_id: UUID,
        *,
        revoke_api_tokens: bool,
    ) -> EndedSessions:
        """Sign a member of an organization out everywhere. A session is not tied to one
        organization, so all of them end; of the API tokens only those of this organization."""
        with administered(self._uow, principal, organization_id) as uow:
            if all(member.user_id != user_id for member in uow.access.members(organization_id)):
                raise NotFoundError("person", user_id)
            return self._end(uow, principal, user_id, organization_id, revoke_api_tokens)

    def _end(
        self,
        uow: UnitOfWork,
        principal: Principal,
        user_id: UUID,
        organization_id: UUID | None,
        revoke_api_tokens: bool,
    ) -> EndedSessions:
        valid_from = uow.access.end_sessions(user_id)
        if valid_from is None:
            raise NotFoundError("person", user_id)
        revoked = (
            uow.access.revoke_tokens(
                now=self._clock(),
                revoked_by=principal.user_id,
                user_id=user_id,
                organization_id=organization_id,
            )
            if revoke_api_tokens
            else ()
        )
        uow.activity.record(
            actor=principal,
            action="user.sessions_ended",
            object_type="user",
            object_id=user_id,
            after={"valid_from": valid_from.isoformat(), "revoked_api_tokens": len(revoked)},
        )
        for token in revoked:
            record_revocation(uow, token, principal)
        return EndedSessions(valid_from, len(revoked))
