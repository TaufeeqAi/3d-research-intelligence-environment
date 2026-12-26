"""What can be exported and deleted, and the records of both (ADR-031)."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.common.errors import InvalidInputError
from app.domain.vocabulary import (
    DeletionKind,
    DeletionOrigin,
    DeletionState,
    DeletionStep,
    ExportState,
    RecordStatus,
)


class RecordGroup(StrEnum):
    """What a person calls the records of a table. A deletion preview counts by these."""

    PROJECTS = "projects"
    PAPERS = "papers"
    FILES = "files"
    EVIDENCE = "evidence"
    CLAIMS = "claims"
    RESULTS = "results"
    ENTITIES = "entities"
    RELATIONSHIPS = "relationships"
    CONFLICTS = "conflicts"
    HYPOTHESES = "hypotheses"
    REVIEWS = "reviews"
    ANNOTATIONS = "annotations"
    ANSWERS = "answers"
    SEARCHES = "searches"
    EXPORTS = "exports"
    PEOPLE = "people"
    # Records that only make sense with one of the above: links, versions, runs, projections.
    SUPPORTING = "supporting"


@dataclass(frozen=True, slots=True)
class LifecycleTarget:
    """A project, a workspace or a tenant: what an export covers or a deletion removes."""

    kind: DeletionKind
    tenant_id: UUID
    workspace_id: UUID | None = None
    project_id: UUID | None = None

    @classmethod
    def of(
        cls, tenant_id: UUID, workspace_id: UUID | None = None, project_id: UUID | None = None
    ) -> LifecycleTarget:
        if project_id is not None:
            if workspace_id is None:
                raise InvalidInputError("a project belongs to a workspace")
            kind = DeletionKind.PROJECT
        else:
            kind = DeletionKind.WORKSPACE if workspace_id is not None else DeletionKind.TENANT
        return cls(kind, tenant_id, workspace_id, project_id)

    @property
    def id(self) -> UUID:
        return self.project_id or self.workspace_id or self.tenant_id

    @property
    def files_prefix(self) -> str:
        """Every stored object of the target has a key under this prefix, and nothing else has."""
        prefix = f"tenants/{self.tenant_id}/"
        if self.workspace_id is not None:
            prefix += f"workspaces/{self.workspace_id}/"
        if self.project_id is not None:
            prefix += f"projects/{self.project_id}/"
        return prefix

    @property
    def has_index_points(self) -> bool:
        """The search index holds the papers of a workspace. A project selects papers and has
        no points of its own, so deleting one leaves the index as it is."""
        return self.kind is not DeletionKind.PROJECT

    def as_json(self) -> dict[str, str]:
        named = {
            "tenant_id": self.tenant_id,
            "workspace_id": self.workspace_id,
            "project_id": self.project_id,
        }
        return {
            "kind": self.kind.value,
            **{name: str(value) for name, value in named.items() if value is not None},
        }


@dataclass(frozen=True, slots=True)
class DeletionRequest:
    """A recorded, approved request, and afterwards the record that the deletion happened.

    It holds identifiers and counts only: it outlives what it names.
    """

    id: UUID
    tenant_id: UUID
    organization_id: UUID | None
    workspace_id: UUID | None
    project_id: UUID | None
    kind: DeletionKind
    origin: DeletionOrigin
    state: DeletionState
    step: DeletionStep
    requested_by: UUID | None
    requested_at: datetime
    execute_after: datetime
    previous_status: RecordStatus
    cancelled_by: UUID | None = None
    cancelled_at: datetime | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    # {"files": n, "index_points": n, "records": {table: n}}
    counts: Mapping[str, Any] = field(default_factory=dict)
    attempts: int = 0
    last_error: str | None = None
    lease_owner: str | None = None
    ledger_at: datetime | None = None

    @property
    def target(self) -> LifecycleTarget:
        return LifecycleTarget(self.kind, self.tenant_id, self.workspace_id, self.project_id)

    def ledger_entry(self, state: DeletionState) -> LedgerEntry:
        return LedgerEntry(
            request_id=self.id,
            target=self.target,
            state=state,
            requested_at=self.requested_at,
            finished_at=self.finished_at,
        )


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    """The copy of a request's outcome that is kept outside the database, so that a database
    restored from a backup can be brought up to date with it."""

    request_id: UUID
    target: LifecycleTarget
    # Cancelled, running (the deletion began, so the target must go) or completed.
    state: DeletionState
    requested_at: datetime
    finished_at: datetime | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "request_id": str(self.request_id),
            **self.target.as_json(),
            "state": self.state.value,
            "requested_at": self.requested_at.isoformat(),
            "finished_at": self.finished_at.isoformat() if self.finished_at else None,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> LedgerEntry:
        def identifier(name: str) -> UUID | None:
            value = data.get(name)
            return UUID(str(value)) if value else None

        try:
            target = LifecycleTarget.of(
                UUID(str(data["tenant_id"])), identifier("workspace_id"), identifier("project_id")
            )
            if target.kind is not DeletionKind(data["kind"]):
                raise ValueError("the kind does not match the identifiers")
            finished = data.get("finished_at")
            return cls(
                request_id=UUID(str(data["request_id"])),
                target=target,
                state=DeletionState(data["state"]),
                requested_at=datetime.fromisoformat(str(data["requested_at"])),
                finished_at=datetime.fromisoformat(str(finished)) if finished else None,
            )
        except (KeyError, ValueError) as error:
            raise InvalidInputError(f"this is not a deletion ledger entry: {error}") from error


@dataclass(frozen=True, slots=True)
class DeletionPreview:
    """What a deletion would remove and what it would leave, counted now."""

    target: LifecycleTarget
    name: str
    removed: Mapping[RecordGroup, int]
    # Papers of a project stay in the workspace library with everything extracted from them.
    kept: Mapping[RecordGroup, int]
    total_records: int


@dataclass(frozen=True, slots=True)
class DataExport:
    """An export of a workspace, or of one of its projects, as one archive file."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID | None
    state: ExportState
    available_at: datetime
    created_at: datetime
    created_by: UUID | None
    counts: Mapping[str, int] = field(default_factory=dict)
    missing_files: int = 0
    sha256: str | None = None
    size_bytes: int | None = None
    error: str | None = None
    attempts: int = 0
    lease_owner: str | None = None
    lease_expires_at: datetime | None = None
    finished_at: datetime | None = None
    expires_at: datetime | None = None

    @property
    def target(self) -> LifecycleTarget:
        return LifecycleTarget.of(self.tenant_id, self.workspace_id, self.project_id)

    @property
    def storage_key(self) -> str:
        """Under the prefix of what was exported, so a deletion takes the export with it."""
        return f"{self.target.files_prefix}exports/{self.id}.zip"

    def is_downloadable(self, now: datetime) -> bool:
        return (
            self.state is ExportState.READY
            and self.expires_at is not None
            and now < self.expires_at
        )


@dataclass(frozen=True, slots=True)
class ExportedFile:
    """An original file that goes into an export."""

    asset_id: UUID
    paper_version_id: UUID
    title: str
    storage_key: str
    sha256: str
    byte_size: int
