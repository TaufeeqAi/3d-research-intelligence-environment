"""Maps domain errors onto HTTP responses."""

from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app.api.schemas import Problem
from app.domain.common.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    InvariantViolationError,
    NotFoundError,
    PermissionDeniedError,
    UnauthenticatedError,
)

_STATUS: dict[type[DomainError], tuple[int, str]] = {
    UnauthenticatedError: (401, "Not authenticated"),
    PermissionDeniedError: (403, "Not allowed"),
    NotFoundError: (404, "Not found"),
    ConflictError: (409, "Conflict"),
    InvalidInputError: (422, "Invalid input"),
    InvariantViolationError: (422, "Rule violated"),
}

# Documented on every protected route.
ERROR_RESPONSES: dict[int | str, dict[str, Any]] = {
    status: {"model": Problem, "description": title}
    for status, title in sorted(set(_STATUS.values()))
}


def _lookup(error: DomainError) -> tuple[int, str]:
    for kind in type(error).__mro__:
        if kind in _STATUS:
            return _STATUS[kind]
    return 400, "Bad request"


async def _handle_domain_error(_: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, DomainError)  # noqa: S101 - registered for DomainError only
    status, title = _lookup(error)
    problem = Problem(title=title, status=status, detail=error.detail, code=error.code)
    return JSONResponse(
        problem.model_dump(), status_code=status, media_type="application/problem+json"
    )


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(DomainError, _handle_domain_error)
