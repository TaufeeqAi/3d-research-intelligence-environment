"""What exports and deletions need from the outside (ADR-031)."""

from collections.abc import Callable, Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any, BinaryIO, Protocol
from uuid import UUID

from app.domain.lifecycle.models import (
    DataExport,
    DeletionPreview,
    DeletionRequest,
    ExportedFile,
    LedgerEntry,
    LifecycleTarget,
)
from app.domain.vocabulary import DeletionState, RecordStatus


@dataclass(frozen=True, slots=True)
class PurgedRows:
    """What one call of the database's purge removed, and whether anything is left."""

    deleted: Mapping[str, int]
    finished: bool


@dataclass(frozen=True, slots=True)
class LifecycleWork:
    """A leased piece of work: "deletion", "export" or "export_expiry"."""

    kind: str
    id: UUID
    tenant_id: UUID


class LifecycleRepository(Protocol):
    """Deletion requests and exports of one tenant. Every method filters on the tenant of its
    unit of work itself, because operator commands run on a connection that is exempt from
    row-level security. Leases and delays run on the database's clock."""

    # ------------------------------------------------------------------ targets
    def status_of(self, target: LifecycleTarget) -> RecordStatus | None:
        """The target's status, or None when it does not exist (any more)."""
        ...

    def set_status(self, target: LifecycleTarget, status: RecordStatus) -> None: ...
    def suspend_target_of(self, request_id: UUID) -> None:
        """Close the target of a running deletion to new work. A worker may not write the status
        of a tenant; for a recorded request the database does it."""
        ...

    def tenant_name(self) -> str | None: ...
    def preview(self, target: LifecycleTarget, name: str) -> DeletionPreview: ...
    def stop_ingestion(self, target: LifecycleTarget) -> int:
        """Cancel the unfinished ingestion jobs of a workspace or tenant; how many. A job that
        a worker holds counts in :meth:`leases` until its lease runs out."""
        ...

    def drop_pending_events(self, target: LifecycleTarget) -> int:
        """Delete the outbox events of the target that no worker is delivering; how many."""
        ...

    def leases(self, target: LifecycleTarget) -> int:
        """Events, exports and cancelled ingestion jobs of the target that a worker may still
        be working on. An export of the whole workspace counts for each of its projects."""
        ...

    # ----------------------------------------------------------------- deletions
    def add_deletion(self, request: DeletionRequest) -> DeletionRequest:
        """Record a request; the result carries the times the database set."""
        ...

    def get_deletion(self, request_id: UUID) -> DeletionRequest | None: ...
    def active_deletion(self, target: LifecycleTarget) -> DeletionRequest | None: ...
    def list_deletions(
        self,
        *,
        workspace_id: UUID | None = None,
        organization_ids: Collection[UUID] | None = None,
        limit: int = 100,
    ) -> list[DeletionRequest]:
        """Newest first; of one workspace and its projects, or of some organizations."""
        ...

    def save_deletion(
        self, request: DeletionRequest, *, expected: DeletionState, held_by: str | None = None
    ) -> bool:
        """Write progress while the request is still in the ``expected`` state and, with
        ``held_by``, while that worker holds the lease. False when it is not, or does not."""
        ...

    def release_deletion(
        self, request_id: UUID, worker_id: str, *, delay: timedelta, error: str | None
    ) -> None:
        """Give the lease back, to be picked up again after ``delay``. An error counts as an
        attempt and is kept for operators."""
        ...

    def lease_deletion(self, request_id: UUID, worker_id: str, lease: timedelta) -> bool:
        """Take the lease of one named request, unless somebody holds it."""
        ...

    def renew_deletion(self, request_id: UUID, worker_id: str, lease: timedelta) -> bool: ...
    def purge_rows(self, request_id: UUID, limit: int) -> PurgedRows: ...
    def remaining(self, request_id: UUID) -> Mapping[str, int]: ...
    def record_completion(self, request: DeletionRequest) -> None:
        """Write the audit event of a finished deletion, without an outbox event: that would be
        a new record of the deleted workspace. Does nothing for a deleted tenant."""
        ...

    # ------------------------------------------------------------------- exports
    def add_export(self, export: DataExport) -> None: ...
    def get_export(self, export_id: UUID) -> DataExport | None: ...
    def list_exports(self, workspace_id: UUID, *, limit: int = 100) -> list[DataExport]: ...
    def save_export(self, export: DataExport, *, held_by: str) -> bool:
        """Write the export and keep or drop its lease; False when the worker lost it, or let
        it run out."""
        ...

    def exports_containing(self, target: LifecycleTarget) -> list[DataExport]:
        """Exports of the whole workspace that may have a stored file: it holds the records of
        a project of the workspace too. An attempt that was cut off can leave a file, so every
        state but expired counts. Nothing for other targets: the files of their exports are
        stored under their own prefix."""
        ...

    def withdraw_export(self, export_id: UUID) -> None:
        """Mark a finished export as expired after its file was deleted."""
        ...

    def renew_export(self, export_id: UUID, worker_id: str, lease: timedelta) -> bool: ...


class LifecycleQueue(Protocol):
    def claim(self, worker_id: str, lease_seconds: int) -> LifecycleWork | None:
        """Lease one due deletion, export or expiry, across tenants."""
        ...


class ObjectStore(Protocol):
    """Object storage as exports and deletions use it, for keys of any tenant."""

    def put_file(self, key: str, path: Path, media_type: str, progress: Callable[[], None]) -> None:
        """Store a file from disk. ``progress`` is called while its bytes are copied and may
        raise to stop."""
        ...

    def open(self, key: str) -> AbstractContextManager[BinaryIO]:
        """Read an object as a stream. Raises NotFoundError when it does not exist."""
        ...

    def delete(self, key: str) -> None:
        """Delete one object. Deleting one that does not exist is not an error."""
        ...

    def delete_prefix(self, prefix: str, limit: int) -> int:
        """Delete up to ``limit`` objects under a tenant's prefix; how many. Zero means that
        nothing is left."""
        ...

    def has_prefix(self, prefix: str) -> bool:
        """Whether any object has a key under the prefix."""
        ...


class IndexPurge(Protocol):
    """Removes a tenant's or a workspace's points from the search index, in every collection of
    this deployment: one of an earlier embedding model may still hold some."""

    def purge(self, tenant_id: UUID, workspace_id: UUID | None) -> int:
        """Delete the points; how many there were. Zero means that nothing was left."""
        ...

    def count(self, tenant_id: UUID, workspace_id: UUID | None) -> int: ...


class DeletionLedger(Protocol):
    """Outcomes of deletion requests, kept outside the database (ADR-031)."""

    def write(self, entry: LedgerEntry) -> None: ...
    def read(self, request_id: UUID) -> LedgerEntry | None: ...
    def entries(self) -> Iterator[LedgerEntry]: ...


class ExportReader(Protocol):
    """One consistent view of the exported records."""

    def records(self) -> Iterator[tuple[str, Iterator[Mapping[str, Any]]]]:
        """Each type of record and its rows, read in pages from the database."""
        ...

    def people(self, user_ids: Collection[UUID]) -> Iterator[Mapping[str, Any]]:
        """The identifiers and display names of the people the exported records name."""
        ...

    def files(self) -> Sequence[ExportedFile]: ...


class ExportSource(Protocol):
    def open(self, export: DataExport) -> AbstractContextManager[ExportReader]:
        """All reads inside see the same moment, whatever is written meanwhile."""
        ...
