"""Maps domain errors onto HTTP responses."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.api.schemas import Problem
from app.application.limits import RateLimitedError, ServerBusyError, TooManyAtOnceError
from app.domain.common.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    InvariantViolationError,
    NotFoundError,
    PayloadTooLargeError,
    PermissionDeniedError,
    UnauthenticatedError,
    UnavailableError,
)
from app.domain.identity.tokens import is_api_token


class SlowRequestError(DomainError):
    """The client took too long to send its request."""

    code = "request_timeout"


class SlowAnswerError(DomainError):
    """The handler took too long. Its work may still go on and be stored."""

    code = "answer_timeout"


class HeadersTooLargeError(DomainError):
    code = "headers_too_large"


class UnknownHostError(DomainError):
    """The request was sent to a name this server does not go by."""

    code = "unknown_host"


class ForeignOriginError(DomainError):
    """A page of another website sent the request."""

    code = "origin_not_allowed"


_STATUS: dict[type[DomainError], tuple[int, str]] = {
    UnauthenticatedError: (401, "Not authenticated"),
    PermissionDeniedError: (403, "Not allowed"),
    NotFoundError: (404, "Not found"),
    ConflictError: (409, "Conflict"),
    InvalidInputError: (422, "Invalid input"),
    InvariantViolationError: (422, "Rule violated"),
    PayloadTooLargeError: (413, "Payload too large"),
    UnavailableError: (503, "Dependency unavailable"),
    # Refused before the work was done (app.api.guard, app.api.protection)
    RateLimitedError: (429, "Too many requests"),
    TooManyAtOnceError: (429, "Too many requests"),
    ServerBusyError: (503, "Server busy"),
    SlowRequestError: (408, "Request timeout"),
    SlowAnswerError: (504, "Answer timeout"),
    HeadersTooLargeError: (431, "Headers too large"),
    UnknownHostError: (400, "Unknown host"),
    ForeignOriginError: (403, "Not allowed"),
}

# Documented on every protected route.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem, "description": title}
    for status, title in sorted(set(_STATUS.values()))
    if status in (401, 403, 404, 409, 422, 429)
}
# Documented on routes that need the search index or a model provider.
SEARCH_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ERROR_RESPONSES,
    503: {"model": Problem, "description": "Dependency unavailable"},
}
# Documented on routes that accept a file.
UPLOAD_ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    **ERROR_RESPONSES,
    413: {"model": Problem, "description": "Payload too large"},
}


def _lookup(error: DomainError) -> tuple[int, str]:
    for kind in type(error).__mro__:
        if kind in _STATUS:
            return _STATUS[kind]
    return 400, "Bad request"


def problem_of(error: DomainError) -> Problem:
    """The problem document a domain error is answered with."""
    status, title = _lookup(error)
    return Problem(title=title, status=status, detail=error.detail, code=error.code)


def bearer_challenge(request: Request) -> str | None:
    """The WWW-Authenticate value of a 401 in OIDC mode (RFC 6750 §3): plain when no token
    was sent, ``invalid_token`` when one was sent and refused. None in development mode,
    whose header is not an HTTP authentication scheme, unless an API token was sent."""
    settings = getattr(request.app.state, "settings", None)
    scheme, _, credentials = request.headers.get("authorization", "").partition(" ")
    sent = credentials.strip() if scheme.lower() == "bearer" else ""
    if getattr(settings, "auth_mode", "dev") != "oidc" and not is_api_token(sent):
        return None
    if sent:
        return 'Bearer realm="research-api", error="invalid_token"'
    return 'Bearer realm="research-api"'


def problem_response(problem: Problem, headers: dict[str, str] | None = None) -> JSONResponse:
    return JSONResponse(
        problem.model_dump(),
        status_code=problem.status,
        media_type="application/problem+json",
        headers=headers or None,
    )


async def _handle_domain_error(request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DomainError)  # noqa: S101 - registered for DomainError only
    problem = problem_of(error)
    headers: dict[str, str] = {}
    if problem.status == 401 and (challenge := bearer_challenge(request)):
        headers["WWW-Authenticate"] = challenge
    if isinstance(error, RateLimitedError):
        headers |= error.headers
    if isinstance(error, (RateLimitedError, TooManyAtOnceError, ServerBusyError)):
        headers["Retry-After"] = str(error.retry_after)
    return problem_response(problem, headers)


async def _handle_validation_error(_: Request, error: Exception) -> JSONResponse:
    """FastAPI's answer to a request that does not fit the schema, without the values of the
    request. They would repeat a provider key, or a body nested so deep that writing it down
    fails."""
    assert isinstance(error, RequestValidationError)  # noqa: S101 - registered for it only
    return JSONResponse(
        {
            "detail": [
                {"type": item["type"], "loc": list(item["loc"]), "msg": item["msg"]}
                for item in error.errors()
            ]
        },
        status_code=422,
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
    app.add_exception_handler(RequestValidationError, _handle_validation_error)
