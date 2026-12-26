"""What API tokens and the end of sessions need from the outside (ADR-035)."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Protocol
from uuid import UUID

from app.domain.identity.tokens import ApiToken, StoredToken
from app.domain.vocabulary import RecordStatus, Role


@dataclass(frozen=True, slots=True)
class OrganizationMember:
    """Somebody with a role in an organization, as its administrators see them."""

    user_id: UUID
    display_name: str
    role: Role
    status: RecordStatus
    sessions_valid_from: datetime | None


class ApiTokenDirectory(Protocol):
    def find(self, lookup_id: str) -> StoredToken | None:
        """The token with this lookup id, in any tenant, or None."""
        ...


class AccessRepository(Protocol):
    """API tokens and sessions of one tenant. Every method filters on the tenant of its unit of
    work itself, because operator commands run on a connection that is exempt from row-level
    security."""

    # ------------------------------------------------------------------- tokens
    def add_token(self, token: ApiToken, digest: str) -> None: ...
    def get_token(self, token_id: UUID) -> ApiToken | None: ...
    def list_tokens(
        self,
        *,
        ended_after: datetime,
        user_id: UUID | None = None,
        organization_id: UUID | None = None,
    ) -> list[ApiToken]:
        """Tokens that work, and those that ended after the given time. Newest first."""
        ...

    def count_active_tokens(self, user_id: UUID, now: datetime) -> int: ...
    def replace_secret(
        self,
        token_id: UUID,
        digest: str,
        *,
        now: datetime,
        previous_valid_until: datetime,
        expires_at: datetime,
    ) -> bool:
        """Give an active token a new secret. False when it is not active any more."""
        ...

    def revoke_tokens(
        self,
        *,
        now: datetime,
        revoked_by: UUID | None,
        token_id: UUID | None = None,
        user_id: UUID | None = None,
        organization_id: UUID | None = None,
    ) -> Sequence[ApiToken]:
        """Revoke every token that matches all that is given and is not revoked yet, and return
        those. With nothing given: every token of the tenant."""
        ...

    def note_use(self, token_id: UUID) -> None:
        """Write down that the token was used, unless that was done within the last minute."""
        ...

    def note_refusal(self, token_id: UUID, *, every: timedelta) -> bool:
        """Whether this refusal is the first in the given time, and so belongs in the audit
        trail."""
        ...

    # ----------------------------------------------------------------- settings
    def tokens_enabled(self, organization_id: UUID) -> bool: ...
    def set_tokens_enabled(
        self, organization_id: UUID, enabled: bool, *, updated_by: UUID
    ) -> None: ...

    # ----------------------------------------------------------------- sessions
    def members(self, organization_id: UUID) -> list[OrganizationMember]: ...
    def end_sessions(self, user_id: UUID) -> datetime | None:
        """End what the person is signed in with now. Sessions that begin after the returned
        time count again. None when there is no such person."""
        ...
