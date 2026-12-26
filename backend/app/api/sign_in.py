"""How programs sign in to the API: with a personal API token (ADR-035).

An API token is recognised by its prefix and is checked as one and as nothing else, in both
authentication modes: it never reaches the check of the identity provider's tokens, and those
never reach this one.
"""

from typing import Annotated, cast

from fastapi import Depends, Request
from fastapi.security import HTTPBearer

from app.application.identity.api_tokens import ApiTokenAuthenticator
from app.core.logging import get_logger
from app.domain.identity.models import Principal
from app.domain.identity.tokens import ApiTokenRefusedError

logger = get_logger(__name__)

# It reads the same header as the access tokens of the provider; this entry is for the API's
# description.
api_token_scheme = HTTPBearer(
    scheme_name="ApiToken",
    description="A personal API token (riat_...), made in the settings of the web app. It can do "
    "at most what its scopes and the present role of its owner allow.",
    auto_error=False,
)


def get_api_token_authenticator(request: Request) -> ApiTokenAuthenticator:
    return cast(ApiTokenAuthenticator, request.app.state.api_token_authenticator)


class ProgramSignIn:
    """The principal of a program. Refusals are logged with their reason and without the token."""

    def __init__(
        self,
        authenticator: Annotated[ApiTokenAuthenticator, Depends(get_api_token_authenticator)],
        _: Annotated[object, Depends(api_token_scheme)],
    ) -> None:
        self._authenticator = authenticator

    def __call__(self, credential: str) -> Principal:
        try:
            return self._authenticator.authenticate(credential)
        except ApiTokenRefusedError as error:
            logger.info("auth.api_token_refused", reason=error.refusal.value)
            raise
