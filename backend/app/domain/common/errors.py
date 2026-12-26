"""Errors raised by the domain and application layers.

Adapters translate them: the API maps each class to an HTTP status, and the database adapter
maps constraint violations onto them, so callers never see driver exceptions.
"""

from uuid import UUID


class DomainError(Exception):
    code = "domain_error"

    def __init__(self, detail: str) -> None:
        super().__init__(detail)
        self.detail = detail


class NotFoundError(DomainError):
    code = "not_found"

    def __init__(self, kind: str, identifier: UUID | str) -> None:
        super().__init__(f"{kind} {identifier} was not found")
        self.kind = kind


class PermissionDeniedError(DomainError):
    code = "permission_denied"


class UnauthenticatedError(DomainError):
    code = "unauthenticated"


class SessionEndedError(UnauthenticatedError):
    """The credential is genuine, but the person or an administrator ended the session it belongs
    to. Signing in again helps, renewing the credential does not."""

    code = "session_ended"


class InvalidInputError(DomainError):
    code = "invalid_input"


class ConflictError(DomainError):
    """The request collides with existing state (duplicate key, stale row version)."""

    code = "conflict"


class InvalidTransitionError(ConflictError):
    code = "invalid_transition"


class InvariantViolationError(DomainError):
    """A rule of the scientific ontology would be broken (scientific-ontology.md §6)."""

    code = "invariant_violation"


class PayloadTooLargeError(InvalidInputError):
    """An uploaded file is larger than the deployment accepts."""

    code = "payload_too_large"


class UnavailableError(DomainError):
    """A service the request depends on (the search index, a model provider) cannot be used
    right now. Nothing was changed; the request can be repeated."""

    code = "dependency_unavailable"
