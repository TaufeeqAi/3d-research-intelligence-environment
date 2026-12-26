"""Request and response bodies of exports and deletions (ADR-031)."""

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, Field

from app.api.schemas import Request, Response
from app.domain.lifecycle.models import RecordGroup
from app.domain.vocabulary import DeletionKind, DeletionState, DeletionStep, ExportState


class DeletionPreview(BaseModel):
    """What deleting a project or a workspace would remove, counted now."""

    kind: DeletionKind
    workspace_id: UUID
    project_id: UUID | None
    # The name to type to confirm.
    name: str
    # Only the kinds of records that occur are listed.
    removed: dict[RecordGroup, int]
    # Deleting a project leaves its papers in the workspace.
    kept: dict[RecordGroup, int]
    total_records: int
    # How long the deletion can be cancelled after it was requested.
    grace_seconds: int


class DeletionConfirm(Request):
    # The name of the project or workspace, typed by the person. The server compares it.
    confirm_name: str = Field(max_length=500)


class Deletion(Response):
    """A requested deletion. After the end it is the record that the deletion happened: it has
    identifiers and numbers, and no name any more."""

    id: UUID
    kind: DeletionKind
    workspace_id: UUID | None
    project_id: UUID | None
    name: str | None
    state: DeletionState
    # Where a running deletion is.
    step: DeletionStep
    requested_at: datetime
    # Nothing is removed before this time.
    execute_after: datetime
    cancelled_at: datetime | None
    started_at: datetime | None
    finished_at: datetime | None
    # What was removed so far: database records, stored files, search index entries.
    records_removed: int
    files_removed: int
    index_points_removed: int
    # The last attempt failed, for example because the storage did not answer. It is repeated.
    retrying: bool
    can_cancel: bool


class DeletionList(BaseModel):
    items: list[Deletion]


class Export(Response):
    """An export of a workspace, or of one project when it names one."""

    id: UUID
    workspace_id: UUID
    project_id: UUID | None
    state: ExportState
    created_at: datetime
    finished_at: datetime | None
    # The file can be downloaded until then.
    expires_at: datetime | None
    # Records per type, people and files in the archive.
    counts: dict[str, int]
    # Original files that were missing or damaged in the store; the manifest names them.
    missing_files: int
    size_bytes: int | None
    sha256: str | None
    error: str | None


class ExportList(BaseModel):
    items: list[Export]
