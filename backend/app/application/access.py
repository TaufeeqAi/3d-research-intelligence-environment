"""Shared access checks for services that work inside a workspace."""

from collections.abc import Callable
from datetime import UTC, datetime
from uuid import UUID

from app.application.ports import UnitOfWork
from app.domain.common.errors import InvalidInputError, NotFoundError, PermissionDeniedError
from app.domain.identity.models import Principal, Workspace
from app.domain.identity.policy import Permission, authorize
from app.domain.vocabulary import RecordStatus

type Clock = Callable[[], datetime]

MAX_PAGE_SIZE = 200


def utc_now() -> datetime:
    return datetime.now(UTC)


def open_workspace(
    uow: UnitOfWork,
    principal: Principal,
    workspace_id: UUID,
    permission: Permission,
    *,
    also_closed: bool = False,
) -> Workspace:
    """Load a workspace the caller may use.

    The unit of work already enforces the tenant boundary, so a workspace of another tenant is
    simply not found; the tenant is compared again here so that this holds even if the database
    did not hide the row. A workspace of an organization the caller has no role in gives the
    same answer: only its members learn that it exists. So does a workspace a program's token is
    not for.
    """
    workspace = uow.identity.get_workspace(workspace_id)
    if (
        workspace is None
        or workspace.tenant_id != principal.tenant_id
        or principal.role_in(workspace.organization_id) is None
        or not principal.may_enter(workspace_id)
    ):
        raise NotFoundError("workspace", workspace_id)
    authorize(principal, workspace.organization_id, permission)
    if principal.token is not None and workspace.status is not RecordStatus.ACTIVE:
        # People can still look around before it is deleted; no program works in it any more.
        raise PermissionDeniedError("this workspace is not active and is closed to API tokens")
    # ``also_closed``: one that waits to be deleted can still be exported (ADR-031).
    needs_active = permission is not Permission.READ and not also_closed
    if needs_active and workspace.status is not RecordStatus.ACTIVE:
        raise InvalidInputError("this workspace is not active and cannot be changed")
    return workspace


def check_page(limit: int, offset: int) -> None:
    if not 1 <= limit <= MAX_PAGE_SIZE or offset < 0:
        raise InvalidInputError(f"limit must be 1..{MAX_PAGE_SIZE} and offset must not be negative")
