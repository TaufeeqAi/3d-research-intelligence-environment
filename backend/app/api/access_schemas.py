"""Request and response bodies of API tokens and sessions (ADR-035)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.schemas import Request, Response
from app.domain.identity.policy import Permission
from app.domain.identity.tokens import MAX_NAME_LENGTH, MAX_OVERLAP_HOURS, TokenState
from app.domain.vocabulary import RecordStatus, Role


class ApiToken(BaseModel):
    """What the server knows about a token. The token itself is not part of it."""

    id: UUID
    name: str
    # The beginning of the token, which is not secret: enough to recognise one that was found.
    shown_as: str
    user_id: UUID
    owner_name: str
    organization_id: UUID
    # None: every workspace of the organization its owner may enter.
    workspace_id: UUID | None
    scopes: list[Permission]
    state: TokenState
    created_at: datetime
    # When the present secret was made: at creation, or when the token was last rotated.
    secret_created_at: datetime
    expires_at: datetime
    # Until when the secret before the last rotation still works, or did.
    previous_valid_until: datetime | None
    # Accurate to about a minute.
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiTokenList(BaseModel):
    items: list[ApiToken]
    # The longest a token may live on this server, in days.
    max_days: int


class ApiTokenCreate(Request):
    organization_id: UUID
    # Only this workspace; left out, every workspace of the organization its owner may enter.
    workspace_id: UUID | None = None
    name: str = Field(min_length=1, max_length=MAX_NAME_LENGTH)
    # Of the permissions only read, manage_projects, write_library and write_claims can be given
    # to a token.
    scopes: list[Permission] = Field(min_length=1, max_length=len(Permission))
    expires_in_days: int = Field(ge=1)


class ApiTokenRotate(Request):
    # How long the present secret keeps working, so a program can be changed without a gap.
    overlap_hours: int = Field(default=24, ge=0, le=MAX_OVERLAP_HOURS)
    expires_in_days: int = Field(ge=1)


class NewApiToken(BaseModel):
    token: ApiToken
    # The whole token. This is the only time the server can show it.
    secret: str


class OrganizationApiTokens(BaseModel):
    # Whether the organization allows API tokens at all.
    enabled: bool
    items: list[ApiToken]


class ApiTokenSettings(Request):
    enabled: bool


class SessionsEnd(Request):
    # Also revoke the API tokens the person's programs use.
    revoke_api_tokens: bool = False


class SessionsEnded(Response):
    """Every session that began before now has ended."""

    revoked_tokens: int


class OrganizationMember(Response):
    user_id: UUID
    display_name: str
    role: Role
    status: RecordStatus
    # When the person's sessions were last ended here.
    sessions_valid_from: datetime | None


class OrganizationMemberList(BaseModel):
    items: list[OrganizationMember]
