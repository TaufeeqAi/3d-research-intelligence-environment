"""Asking for a deletion, watching it and calling it off (ADR-031).

A request suspends its target at once: nothing new starts there, what exists can still be read
and exported. Nothing is removed before the grace period ends, and until then an administrator
can cancel. The removal itself is :mod:`app.application.lifecycle.runner`.
"""

from dataclasses import dataclass, replace
from datetime import timedelta
from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal, Workspace
from app.domain.identity.policy import Permission, is_allowed
from app.domain.lifecycle.models import DeletionPreview, DeletionRequest, LifecycleTarget
from app.domain.vocabulary import (
    DeletionKind,
    DeletionOrigin,
    DeletionState,
    DeletionStep,
    RecordStatus,
)

_PERMISSIONS = {
    DeletionKind.PROJECT: Permission.EXPORT_AND_DELETE_PROJECTS,
    DeletionKind.WORKSPACE: Permission.EXPORT_AND_DELETE_WORKSPACES,
}


@dataclass(frozen=True, slots=True)
class DeletionSettings:
    # How long an administrator can change their mind.
    grace: timedelta = timedelta(days=7)
    # Requests that were already running when the target was suspended get this long to end,
    # however short the grace period is.
    settle: timedelta = timedelta(minutes=15)

    @property
    def delay(self) -> timedelta:
        return max(self.grace, self.settle)


@dataclass(frozen=True, slots=True)
class DeletionView:
    """A request as people see it. The name is known only while the target exists."""

    request: DeletionRequest
    name: str | None
    # Whether this caller could cancel it now.
    can_cancel: bool


def permission_for(target: LifecycleTarget) -> Permission:
    """The permission to export or delete a project or a workspace. Nobody can delete a tenant
    through the product; that is an operator's command."""
    permission = _PERMISSIONS.get(target.kind)
    if permission is None:
        raise PermissionDeniedError("an organization's data is deleted by the operator")
    return permission


def open_records(uow: UnitOfWork, principal: Principal, workspace_id: UUID) -> Workspace:
    """Open a workspace to look up one of its exports or deletions. Checked before the lookup,
    so that a person who may do neither does not learn whether a record exists. Whoever may
    export or delete a workspace may also do it to its projects."""
    needed = Permission.EXPORT_AND_DELETE_PROJECTS
    return open_workspace(uow, principal, workspace_id, needed, also_closed=True)


def open_target(
    uow: UnitOfWork, principal: Principal, workspace_id: UUID, project_id: UUID | None
) -> tuple[Workspace, LifecycleTarget, str]:
    """Load what is to be exported or deleted and check that the caller may do that. A
    suspended target can still be opened: a last export must be possible before it goes."""
    target = LifecycleTarget.of(principal.tenant_id, workspace_id, project_id)
    workspace = open_workspace(
        uow, principal, workspace_id, permission_for(target), also_closed=True
    )
    if project_id is None:
        return workspace, target, workspace.name
    project = uow.identity.get_project(workspace.id, project_id)
    if project is None:
        raise NotFoundError("project", project_id)
    return workspace, target, project.name


def confirm_name(name: str, typed: str) -> None:
    if typed.strip() != name.strip():
        raise InvalidInputError("the name you typed does not match; nothing was deleted")


def suspend(uow: UnitOfWork, target: LifecycleTarget) -> int:
    """Close the target to new work and stop the ingestion that is under way."""
    uow.lifecycle.set_status(target, RecordStatus.SUSPENDED)
    return uow.lifecycle.stop_ingestion(target)


class DeletionService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        *,
        settings: DeletionSettings | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._settings = settings or DeletionSettings()
        self._clock = clock

    @property
    def grace(self) -> timedelta:
        return self._settings.grace

    # ------------------------------------------------------------------- before
    def preview(
        self, principal: Principal, workspace_id: UUID, project_id: UUID | None = None
    ) -> DeletionPreview:
        """What the deletion would remove and leave, counted now."""
        with self._uow.begin(principal.tenant_id) as uow:
            _, target, name = open_target(uow, principal, workspace_id, project_id)
            return uow.lifecycle.preview(target, name)

    def request(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID | None = None,
        *,
        typed_name: str,
    ) -> DeletionView:
        """Record the request and suspend the target. The caller confirms by typing its name."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace, target, name = open_target(uow, principal, workspace_id, project_id)
            confirm_name(name, typed_name)
            if target.kind is DeletionKind.PROJECT and workspace.status is not RecordStatus.ACTIVE:
                raise InvalidInputError("this workspace is not active and cannot be changed")
            if uow.lifecycle.active_deletion(target) is not None:
                raise ConflictError("this is already waiting to be deleted")
            status = uow.lifecycle.status_of(target)
            if status is None:
                raise NotFoundError(target.kind.value, target.id)
            now = self._clock()
            preview = uow.lifecycle.preview(target, name)
            request = uow.lifecycle.add_deletion(
                DeletionRequest(
                    id=new_id(),
                    tenant_id=principal.tenant_id,
                    organization_id=workspace.organization_id,
                    workspace_id=target.workspace_id,
                    project_id=target.project_id,
                    kind=target.kind,
                    origin=DeletionOrigin.USER,
                    state=DeletionState.PENDING,
                    step=DeletionStep.STOP,
                    requested_by=principal.user_id,
                    requested_at=now,
                    execute_after=now + self._settings.delay,
                    previous_status=status,
                )
            )
            stopped = suspend(uow, target)
            uow.activity.record(
                actor=principal,
                action="deletion.requested",
                object_type="deletion_request",
                object_id=request.id,
                workspace_id=target.workspace_id,
                project_id=target.project_id,
                after={
                    "kind": target.kind.value,
                    "execute_after": request.execute_after.isoformat(),
                    "records": preview.total_records,
                    "ingestion_jobs_cancelled": stopped,
                },
            )
            return DeletionView(request, name, can_cancel=True)

    # -------------------------------------------------------------------- after
    def list_for_workspace(self, principal: Principal, workspace_id: UUID) -> list[DeletionView]:
        """The requests about a workspace and its projects. Everyone who may read the workspace
        sees that it, or a project of it, is going away."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.READ)
            projects = {p.id: p.name for p in uow.identity.list_projects(workspace.id)}
            return [
                DeletionView(
                    request,
                    projects.get(request.project_id) if request.project_id else workspace.name,
                    self._can_cancel(principal, request),
                )
                for request in uow.lifecycle.list_deletions(workspace_id=workspace.id)
            ]

    def list_for_organizations(self, principal: Principal) -> list[DeletionView]:
        """Every request in the organizations the caller administers, also those whose
        workspace is gone: this is where the end of a workspace's deletion can be seen."""
        organizations = [
            organization
            for organization in principal.roles
            if is_allowed(principal, organization, Permission.EXPORT_AND_DELETE_WORKSPACES)
        ]
        if not organizations:
            return []
        with self._uow.begin(principal.tenant_id) as uow:
            names = {w.id: w.name for w in uow.identity.list_workspaces(organizations)}
            views: list[DeletionView] = []
            for request in uow.lifecycle.list_deletions(organization_ids=organizations):
                name = names.get(request.workspace_id) if request.workspace_id else None
                if request.workspace_id and request.project_id:
                    project = uow.identity.get_project(request.workspace_id, request.project_id)
                    name = project.name if project else None
                views.append(DeletionView(request, name, self._can_cancel(principal, request)))
            return views

    def cancel(self, principal: Principal, workspace_id: UUID, request_id: UUID) -> DeletionView:
        """Call a deletion off and give the target its former status back. Ingestion that was
        stopped stays stopped; it can be started again."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_records(uow, principal, workspace_id)
            request = uow.lifecycle.get_deletion(request_id)
            if request is None or request.workspace_id != workspace.id:
                raise NotFoundError("deletion request", request_id)
            _, target, name = open_target(uow, principal, workspace.id, request.project_id)
            cancelled = replace(
                request,
                state=DeletionState.CANCELLED,
                cancelled_by=principal.user_id,
                cancelled_at=self._clock(),
            )
            if not uow.lifecycle.save_deletion(cancelled, expected=DeletionState.PENDING):
                raise ConflictError("this deletion can no longer be cancelled")
            uow.lifecycle.set_status(target, request.previous_status)
            uow.activity.record(
                actor=principal,
                action="deletion.cancelled",
                object_type="deletion_request",
                object_id=request.id,
                workspace_id=target.workspace_id,
                project_id=target.project_id,
                after={"kind": target.kind.value},
            )
            return DeletionView(cancelled, name, can_cancel=False)

    @staticmethod
    def _can_cancel(principal: Principal, request: DeletionRequest) -> bool:
        return (
            request.state is DeletionState.PENDING
            and request.organization_id is not None
            and is_allowed(principal, request.organization_id, permission_for(request.target))
        )
