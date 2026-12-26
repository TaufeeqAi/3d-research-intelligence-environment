"""What a client needs before it signs in: the server's versions and how to sign in (ADR-029).

The desktop app reads this first, from the server address the person typed, so it can refuse a
server it cannot work with and start the right sign-in. It is public and carries no secrets.
"""

from typing import Annotated, Literal

from fastapi import APIRouter, Response
from pydantic import BaseModel, Field

from app import __version__
from app.api.dependencies import SettingsDep
from app.api.guard import GuardedRoute
from app.core.config import Settings

router = APIRouter(route_class=GuardedRoute, tags=["system"])

# The major version of the API under /api/v1. A client states the majors it supports.
API_VERSION = "1"


class DevelopmentSignIn(BaseModel):
    """The caller names a registered user (local work and tests only)."""

    mode: Literal["dev"] = "dev"


class OidcSignIn(BaseModel):
    """Authorization code flow with PKCE against an OpenID provider."""

    mode: Literal["oidc"] = "oidc"
    issuer: str = Field(
        description="The provider. Clients read {issuer}/.well-known/openid-configuration."
    )
    web_client_id: str = Field(description="Public client for the web app.")
    desktop_client_id: str = Field(description="Public client for the desktop app.")
    scopes: list[str] = Field(description="Scopes to request; always includes openid.")
    audience: str | None = Field(
        default=None,
        description="Sent as the audience parameter of the authorization request when set.",
    )


SignInMethod = Annotated[DevelopmentSignIn | OidcSignIn, Field(discriminator="mode")]


class ServerMeta(BaseModel):
    service: str
    version: str = Field(description="Version of the server build.")
    api_version: str = Field(description="Major version of the API, e.g. '1' for /api/v1.")
    min_desktop_version: str = Field(
        description="The oldest desktop app version this server works with."
    )
    environment: str
    sign_in: SignInMethod


def sign_in_method(settings: Settings) -> DevelopmentSignIn | OidcSignIn:
    if settings.auth_mode == "dev":
        return DevelopmentSignIn()
    # The settings validator guarantees these are present in oidc mode.
    web_client = settings.oidc_web_client_id or ""
    return OidcSignIn(
        issuer=(settings.oidc_issuer or "").rstrip("/"),
        web_client_id=web_client,
        desktop_client_id=settings.oidc_desktop_client_id or web_client,
        scopes=settings.oidc_scope_list,
        audience=settings.oidc_authorize_audience,
    )


@router.get(
    "/meta",
    operation_id="getServerMeta",
    summary="Server versions and sign-in method, read by clients before they sign in",
)
def get_server_meta(settings: SettingsDep, response: Response) -> ServerMeta:
    # Short-lived: a server that changes its sign-in method is noticed on the next start.
    response.headers["Cache-Control"] = "public, max-age=60"
    return ServerMeta(
        service=settings.service_name,
        version=__version__,
        api_version=API_VERSION,
        min_desktop_version=settings.min_desktop_version,
        environment=settings.environment,
        sign_in=sign_in_method(settings),
    )
