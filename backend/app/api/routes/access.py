"""API tokens for programs, and ending sessions (ADR-035, SEC-ID-4, SEC-ID-5).

No API token can use these routes, whatever its scopes: the router is included with
``get_person``. A stolen token can therefore not make itself permanent.
"""

from datetime import UTC, datetime
from uuid import UUID

from fastapi import APIRouter, Response, status

from app.api import access_schemas as schemas
from app.api.dependencies import ApiTokensDep, PrincipalDep, SessionsDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.domain.identity.tokens import ApiToken, NewSecret

router = APIRouter(route_class=GuardedRoute, tags=["access"], responses=ERROR_RESPONSES)


def _token(token: ApiToken) -> schemas.ApiToken:
    return schemas.ApiToken(
        id=token.id,
        name=token.name,
        shown_as=token.shown_as,
        user_id=token.user_id,
        owner_name=token.owner_name,
        organization_id=token.organization_id,
        workspace_id=token.workspace_id,
        scopes=sorted(token.scopes),
        state=token.state(datetime.now(UTC)),
        created_at=token.created_at,
        secret_created_at=token.secret_created_at,
        expires_at=token.expires_at,
        previous_valid_until=token.previous_valid_until,
        last_used_at=token.last_used_at,
        revoked_at=token.revoked_at,
    )


def _new_token(response: Response, token: ApiToken, secret: NewSecret) -> schemas.NewApiToken:
    # Shown once: no cache on the way may keep it.
    response.headers["Cache-Control"] = "no-store"
    return schemas.NewApiToken(token=_token(token), secret=secret.text)


# --------------------------------------------------------------------------- one's own tokens
@router.get("/api-tokens", operation_id="listApiTokens")
def list_api_tokens(principal: PrincipalDep, tokens: ApiTokensDep) -> schemas.ApiTokenList:
    """The caller's tokens, newest first. One that ended stays in the list for 90 days."""
    return schemas.ApiTokenList(
        items=[_token(token) for token in tokens.own(principal)],
        max_days=tokens.max_lifetime_days,
    )


@router.post("/api-tokens", operation_id="createApiToken", status_code=status.HTTP_201_CREATED)
def create_api_token(
    body: schemas.ApiTokenCreate,
    principal: PrincipalDep,
    tokens: ApiTokensDep,
    response: Response,
) -> schemas.NewApiToken:
    """Make a token for a program that acts for the caller. Its text is in this answer only."""
    token, secret = tokens.create(
        principal,
        organization_id=body.organization_id,
        workspace_id=body.workspace_id,
        name=body.name,
        scopes=body.scopes,
        lifetime_days=body.expires_in_days,
    )
    return _new_token(response, token, secret)


@router.post("/api-tokens/{token_id}/rotate", operation_id="rotateApiToken")
def rotate_api_token(
    token_id: UUID,
    body: schemas.ApiTokenRotate,
    principal: PrincipalDep,
    tokens: ApiTokensDep,
    response: Response,
) -> schemas.NewApiToken:
    """Give a token a new secret. The present one keeps working for the overlap."""
    token, secret = tokens.rotate(
        principal,
        token_id,
        overlap_hours=body.overlap_hours,
        lifetime_days=body.expires_in_days,
    )
    return _new_token(response, token, secret)


@router.delete(
    "/api-tokens/{token_id}",
    operation_id="revokeApiToken",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_api_token(token_id: UUID, principal: PrincipalDep, tokens: ApiTokensDep) -> None:
    """Stop a token at once and for good."""
    tokens.revoke(principal, token_id)


# ------------------------------------------------------------------ the organization's tokens
@router.get("/organizations/{organization_id}/api-tokens", operation_id="listOrganizationApiTokens")
def list_organization_api_tokens(
    organization_id: UUID, principal: PrincipalDep, tokens: ApiTokensDep
) -> schemas.OrganizationApiTokens:
    """Every token for the organization, whoever it belongs to. For administrators."""
    found = tokens.of_organization(principal, organization_id)
    return schemas.OrganizationApiTokens(
        enabled=found.enabled, items=[_token(token) for token in found.tokens]
    )


@router.delete(
    "/organizations/{organization_id}/api-tokens/{token_id}",
    operation_id="revokeOrganizationApiToken",
    status_code=status.HTTP_204_NO_CONTENT,
)
def revoke_organization_api_token(
    organization_id: UUID, token_id: UUID, principal: PrincipalDep, tokens: ApiTokensDep
) -> None:
    """Stop anybody's token for the organization, at once and for good. For administrators."""
    tokens.revoke_in_organization(principal, organization_id, token_id)


@router.put(
    "/organizations/{organization_id}/api-token-settings",
    operation_id="setApiTokenSettings",
    status_code=status.HTTP_204_NO_CONTENT,
)
def set_api_token_settings(
    organization_id: UUID,
    body: schemas.ApiTokenSettings,
    principal: PrincipalDep,
    tokens: ApiTokensDep,
) -> None:
    """Allow API tokens in the organization, or stop them all. For administrators."""
    tokens.set_enabled(principal, organization_id, body.enabled)


# ------------------------------------------------------------------------------------ sessions
@router.post("/me/sessions/end", operation_id="endMySessions")
def end_my_sessions(
    body: schemas.SessionsEnd, principal: PrincipalDep, sessions: SessionsDep
) -> schemas.SessionsEnded:
    """Sign the caller out of every browser and device, this one too."""
    ended = sessions.end_own(principal, revoke_api_tokens=body.revoke_api_tokens)
    return schemas.SessionsEnded.model_validate(ended)


@router.get("/organizations/{organization_id}/members", operation_id="listOrganizationMembers")
def list_organization_members(
    organization_id: UUID, principal: PrincipalDep, sessions: SessionsDep
) -> schemas.OrganizationMemberList:
    """Who has a role in the organization. For administrators."""
    return schemas.OrganizationMemberList(
        items=[
            schemas.OrganizationMember.model_validate(member)
            for member in sessions.members(principal, organization_id)
        ]
    )


@router.post(
    "/organizations/{organization_id}/members/{user_id}/sessions/end",
    operation_id="endMemberSessions",
)
def end_member_sessions(
    organization_id: UUID,
    user_id: UUID,
    body: schemas.SessionsEnd,
    principal: PrincipalDep,
    sessions: SessionsDep,
) -> schemas.SessionsEnded:
    """Sign a member out of every browser and device. For administrators."""
    ended = sessions.end_for(
        principal, organization_id, user_id, revoke_api_tokens=body.revoke_api_tokens
    )
    return schemas.SessionsEnded.model_validate(ended)
