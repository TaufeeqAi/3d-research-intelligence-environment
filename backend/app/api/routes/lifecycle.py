"""Exporting and deleting a project or a workspace (ADR-031, SEC-DP-5, SEC-DP-6).

A deletion is asked for with the target's name, waits for the grace period and then runs in a
worker. An export is prepared by a worker and downloaded through this API, never through a link
that would work for somebody else.
"""

from collections.abc import Iterator
from contextlib import ExitStack
from typing import BinaryIO
from uuid import UUID

from fastapi import APIRouter, status
from fastapi.responses import StreamingResponse

from app.api import lifecycle_schemas as schemas
from app.api.dependencies import DeletionsDep, ExportsDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES, SEARCH_ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.application.lifecycle.deletion import DeletionService, DeletionView
from app.application.lifecycle.export import ARCHIVE_MEDIA_TYPE
from app.domain.identity.models import Principal
from app.domain.lifecycle.models import DataExport
from app.domain.vocabulary import DeletionState

router = APIRouter(
    route_class=GuardedRoute, tags=["export and deletion"], responses=ERROR_RESPONSES
)

_BLOCK = 1024 * 1024


def _deletion(view: DeletionView) -> schemas.Deletion:
    request = view.request
    return schemas.Deletion(
        id=request.id,
        kind=request.kind,
        workspace_id=request.workspace_id,
        project_id=request.project_id,
        name=view.name,
        state=request.state,
        step=request.step,
        requested_at=request.requested_at,
        execute_after=request.execute_after,
        cancelled_at=request.cancelled_at,
        started_at=request.started_at,
        finished_at=request.finished_at,
        records_removed=sum(request.counts.get("records", {}).values()),
        files_removed=request.counts.get("files", 0),
        index_points_removed=request.counts.get("index_points", 0),
        retrying=request.state is DeletionState.RUNNING and request.last_error is not None,
        can_cancel=view.can_cancel,
    )


def _export(export: DataExport) -> schemas.Export:
    return schemas.Export.model_validate(export)


def _preview(
    deletions: DeletionService, principal: Principal, workspace_id: UUID, project_id: UUID | None
) -> schemas.DeletionPreview:
    preview = deletions.preview(principal, workspace_id, project_id)
    return schemas.DeletionPreview(
        kind=preview.target.kind,
        workspace_id=workspace_id,
        project_id=project_id,
        name=preview.name,
        removed=dict(preview.removed),
        kept=dict(preview.kept),
        total_records=preview.total_records,
        grace_seconds=int(deletions.grace.total_seconds()),
    )


# ------------------------------------------------------------------------ deletion
@router.get("/workspaces/{workspace_id}/deletion-preview", operation_id="previewWorkspaceDeletion")
def preview_workspace_deletion(
    workspace_id: UUID, principal: PrincipalDep, deletions: DeletionsDep
) -> schemas.DeletionPreview:
    """What deleting the workspace would remove."""
    return _preview(deletions, principal, workspace_id, None)


@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/deletion-preview",
    operation_id="previewProjectDeletion",
)
def preview_project_deletion(
    workspace_id: UUID, project_id: UUID, principal: PrincipalDep, deletions: DeletionsDep
) -> schemas.DeletionPreview:
    """What deleting the project would remove, and what stays in the workspace."""
    return _preview(deletions, principal, workspace_id, project_id)


@router.post(
    "/workspaces/{workspace_id}/deletion",
    operation_id="deleteWorkspace",
    status_code=status.HTTP_202_ACCEPTED,
)
def delete_workspace(
    workspace_id: UUID,
    body: schemas.DeletionConfirm,
    principal: PrincipalDep,
    deletions: DeletionsDep,
) -> schemas.Deletion:
    """Close the workspace and delete it, with its projects, papers and files, after the grace
    period. Organization administrators only."""
    return _deletion(deletions.request(principal, workspace_id, typed_name=body.confirm_name))


@router.post(
    "/workspaces/{workspace_id}/projects/{project_id}/deletion",
    operation_id="deleteProject",
    status_code=status.HTTP_202_ACCEPTED,
)
def delete_project(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.DeletionConfirm,
    principal: PrincipalDep,
    deletions: DeletionsDep,
) -> schemas.Deletion:
    """Close the project and delete it after the grace period. Its papers stay in the workspace."""
    return _deletion(
        deletions.request(principal, workspace_id, project_id, typed_name=body.confirm_name)
    )


@router.get("/workspaces/{workspace_id}/deletions", operation_id="listDeletions")
def list_deletions(
    workspace_id: UUID, principal: PrincipalDep, deletions: DeletionsDep
) -> schemas.DeletionList:
    """Deletions of the workspace and its projects, newest first."""
    views = deletions.list_for_workspace(principal, workspace_id)
    return schemas.DeletionList(items=[_deletion(view) for view in views])


@router.get("/deletions", operation_id="listOrganizationDeletions")
def list_organization_deletions(
    principal: PrincipalDep, deletions: DeletionsDep
) -> schemas.DeletionList:
    """Deletions in the organizations the caller administers, also of workspaces that are gone.
    Empty for everyone else."""
    views = deletions.list_for_organizations(principal)
    return schemas.DeletionList(items=[_deletion(view) for view in views])


@router.post(
    "/workspaces/{workspace_id}/deletions/{deletion_id}/cancel", operation_id="cancelDeletion"
)
def cancel_deletion(
    workspace_id: UUID, deletion_id: UUID, principal: PrincipalDep, deletions: DeletionsDep
) -> schemas.Deletion:
    """Call a deletion off while its grace period lasts, and open the target again."""
    return _deletion(deletions.cancel(principal, workspace_id, deletion_id))


# ------------------------------------------------------------------------- exports
@router.post(
    "/workspaces/{workspace_id}/exports",
    operation_id="exportWorkspace",
    status_code=status.HTTP_202_ACCEPTED,
)
def export_workspace(
    workspace_id: UUID, principal: PrincipalDep, exports: ExportsDep
) -> schemas.Export:
    """Prepare an archive of the whole workspace. Organization administrators only."""
    return _export(exports.request(principal, workspace_id))


@router.post(
    "/workspaces/{workspace_id}/projects/{project_id}/exports",
    operation_id="exportProject",
    status_code=status.HTTP_202_ACCEPTED,
)
def export_project(
    workspace_id: UUID, project_id: UUID, principal: PrincipalDep, exports: ExportsDep
) -> schemas.Export:
    """Prepare an archive of the project: its records, its papers and their original files."""
    return _export(exports.request(principal, workspace_id, project_id))


@router.get("/workspaces/{workspace_id}/exports", operation_id="listExports")
def list_exports(
    workspace_id: UUID,
    principal: PrincipalDep,
    exports: ExportsDep,
    project_id: UUID | None = None,
) -> schemas.ExportList:
    """The exports the caller may download, newest first; of one project with ``project_id``."""
    found = exports.list_exports(principal, workspace_id, project_id)
    return schemas.ExportList(items=[_export(export) for export in found])


@router.get("/workspaces/{workspace_id}/exports/{export_id}", operation_id="getExport")
def get_export(
    workspace_id: UUID, export_id: UUID, principal: PrincipalDep, exports: ExportsDep
) -> schemas.Export:
    return _export(exports.get(principal, workspace_id, export_id))


def _blocks(body: BinaryIO, opened: ExitStack) -> Iterator[bytes]:
    with opened:
        while block := body.read(_BLOCK):
            yield block


@router.get(
    "/workspaces/{workspace_id}/exports/{export_id}/content",
    operation_id="downloadExport",
    response_class=StreamingResponse,
    responses={
        **SEARCH_ERROR_RESPONSES,
        200: {"content": {ARCHIVE_MEDIA_TYPE: {}}, "description": "The archive"},
    },
)
def download_export(
    workspace_id: UUID, export_id: UUID, principal: PrincipalDep, exports: ExportsDep
) -> StreamingResponse:
    """The archive of a finished export, until it expires. Every download is recorded."""
    export, content = exports.download(principal, workspace_id, export_id)
    # Opened here, so that a missing file is an answer and not a broken stream.
    opened = ExitStack()
    body = opened.enter_context(content)
    name = f"research-export-{export.created_at:%Y-%m-%d}-{str(export.id)[-8:]}.zip"
    return StreamingResponse(
        _blocks(body, opened),
        media_type=ARCHIVE_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{name}"',
            "Content-Length": str(export.size_bytes),
            "Cache-Control": "private, no-store",
            "X-Content-Type-Options": "nosniff",
        },
    )
