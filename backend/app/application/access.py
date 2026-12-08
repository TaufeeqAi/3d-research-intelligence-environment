"""Shared access checks for services that work inside a workspace."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from app.application.ports import UnitOfWork
from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.identity.models import Principal, Workspace
from app.domain.identity.policy import Permission, authorize
from app.domain.vocabulary import RecordStatus

type Clock = Callable[[], datetime]

MAX_PAGE_SIZE = 200


def utc_now() -> datetime:
    return datetime.now(UTC)


def open_workspace(
    uow: UnitOfWork, principal: Principal, workspace_id: UUID, permission: Permission
) -> Workspace:
    """Load a workspace the caller may use.

    The unit of work already enforces the tenant boundary, so a workspace of another tenant is
    simply not found.
    """
    workspace = uow.identity.get_workspace(workspace_id)
    if workspace is None:
        raise NotFoundError("workspace", workspace_id)
    authorize(principal, workspace.organization_id, permission)
    if permission is not Permission.READ and workspace.status is not RecordStatus.ACTIVE:
        raise InvalidInputError("this workspace is not active and cannot be changed")
    return workspace


def check_page(limit: int, offset: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE or offset < 0:
        raise InvalidInputError(f"limit must be 1..{MAX_PAGE_SIZE} and offset must not be negative")
