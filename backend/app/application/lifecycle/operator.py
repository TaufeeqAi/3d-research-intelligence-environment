"""What only an operator does: deleting a tenant, and re-applying deletions after a restore.

These use cases run on the schema owner's connection, through the command line (app.cli). The
application role cannot record a request to delete a tenant: the database refuses it.
"""

from collections.abc import Iterable, Iterator
from dataclasses import dataclass, replace
from datetime import timedelta
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.lifecycle.deletion import DeletionSettings, confirm_name, suspend
from app.application.lifecycle.ports import DeletionLedger, IndexPurge, ObjectStore
from app.application.lifecycle.runner import DeletionRunner
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import ConflictError, NotFoundError
from app.domain.common.ids import new_id
from app.domain.lifecycle.models import (
    DeletionPreview,
    DeletionRequest,
    LedgerEntry,
    LifecycleTarget,
)
from app.domain.vocabulary import (
    DeletionKind,
    DeletionOrigin,
    DeletionState,
    DeletionStep,
    RecordStatus,
)

_LEASE = timedelta(minutes=15)
_WORKER = "reapply-deletions"


class Reapplied(StrEnum):
    NOTHING_LEFT = "nothing_left"
    WOULD_DELETE = "would_delete"
    DELETED = "deleted"
    WOULD_CANCEL = "would_cancel"
    CANCELLED = "cancelled"
    FAILED = "failed"


@dataclass(frozen=True, slots=True)
class ReapplyOutcome:
    entry: LedgerEntry
    outcome: Reapplied
    # What was found of the target before anything was done.
    records: int = 0
    index_points: int = 0
    had_files: bool = False
    error: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "request_id": str(self.entry.request_id),
            **self.entry.target.as_json(),
            "outcome": self.outcome.value,
            "records": self.records,
            "index_points": self.index_points,
            "had_files": self.had_files,
            "error": self.error,
        }


class DeletionRecords(Protocol):
    def all_deletions(self) -> Iterator[DeletionRequest]:
        """The requests of every tenant, oldest first."""
        ...


class LifecycleOperator:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        records: DeletionRecords,
        runner: DeletionRunner,
        objects: ObjectStore,
        index: IndexPurge,
        ledger: DeletionLedger,
        *,
        settings: DeletionSettings | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._records = records
        self._runner = runner
        self._objects = objects
        self._index = index
        self._ledger = ledger
        self._settings = settings or DeletionSettings()
        self._clock = clock

    # ------------------------------------------------------------------- tenants
    @staticmethod
    def _tenant(uow: UnitOfWork, tenant_id: UUID) -> tuple[LifecycleTarget, str]:
        name = uow.lifecycle.tenant_name()
        if name is None:
            raise NotFoundError("tenant", tenant_id)
        return LifecycleTarget.of(tenant_id), name

    def preview_tenant(self, tenant_id: UUID) -> DeletionPreview:
        with self._uow.begin(tenant_id) as uow:
            target, name = self._tenant(uow, tenant_id)
            return uow.lifecycle.preview(target, name)

    def delete_tenant(self, tenant_id: UUID, *, typed_name: str) -> DeletionRequest:
        """Record the request and suspend the tenant: nobody can sign in from now on. A worker
        removes everything after the grace period."""
        with self._uow.begin(tenant_id) as uow:
            target, name = self._tenant(uow, tenant_id)
            confirm_name(name, typed_name)
            if uow.lifecycle.active_deletion(target) is not None:
                raise ConflictError("this is already waiting to be deleted")
            preview = uow.lifecycle.preview(target, name)
            request = self._add(uow, target, DeletionOrigin.OPERATOR, self._settings.delay)
            suspend(uow, target)
            uow.activity.record(
                actor=None,
                action="deletion.requested",
                object_type="deletion_request",
                object_id=request.id,
                after={
                    "kind": target.kind.value,
                    "execute_after": request.execute_after.isoformat(),
                    "records": preview.total_records,
                },
            )
            return request

    def cancel_tenant_deletion(self, tenant_id: UUID) -> DeletionRequest:
        with self._uow.begin(tenant_id) as uow:
            target, _ = self._tenant(uow, tenant_id)
            request = uow.lifecycle.active_deletion(target)
            if request is None:
                raise NotFoundError("a pending deletion of tenant", tenant_id)
            return self._cancel(uow, request)

    def _cancel(self, uow: UnitOfWork, request: DeletionRequest) -> DeletionRequest:
        cancelled = replace(request, state=DeletionState.CANCELLED, cancelled_at=self._clock())
        if not uow.lifecycle.save_deletion(cancelled, expected=DeletionState.PENDING):
            raise ConflictError("this deletion can no longer be cancelled")
        uow.lifecycle.set_status(request.target, request.previous_status)
        uow.activity.record(
            actor=None,
            action="deletion.cancelled",
            object_type="deletion_request",
            object_id=request.id,
            workspace_id=request.workspace_id,
            project_id=request.project_id,
            after={"kind": request.kind.value},
        )
        return cancelled

    def _add(
        self, uow: UnitOfWork, target: LifecycleTarget, origin: DeletionOrigin, delay: timedelta
    ) -> DeletionRequest:
        now = self._clock()
        return uow.lifecycle.add_deletion(
            DeletionRequest(
                id=new_id(),
                tenant_id=target.tenant_id,
                organization_id=None,
                workspace_id=target.workspace_id,
                project_id=target.project_id,
                kind=target.kind,
                origin=origin,
                state=DeletionState.PENDING,
                step=DeletionStep.STOP,
                requested_by=None,
                requested_at=now,
                execute_after=now + delay,
                previous_status=uow.lifecycle.status_of(target) or RecordStatus.ACTIVE,
            )
        )

    # -------------------------------------------------------------- after a restore
    def list_deletions(self) -> Iterator[DeletionRequest]:
        return self._records.all_deletions()

    def reapply(
        self, extra: Iterable[LedgerEntry] = (), *, dry_run: bool = False
    ) -> Iterator[ReapplyOutcome]:
        """Bring restored systems up to date with every deletion on record.

        The records are the requests in this database, the ledger in the object storage, and
        ``extra`` entries from a file an operator kept. Cancellations come first: a backup made
        during a grace period holds a request that may have been cancelled since, and it must
        not run. Then everything whose deletion had begun is deleted again, wherever anything
        of it is found. Running this at any other time finds nothing to do, or a file that was
        written late.
        """
        cancelled: dict[UUID, LedgerEntry] = {}
        gone: dict[LifecycleTarget, LedgerEntry] = {}
        recorded = (r.ledger_entry(r.state) for r in self._records.all_deletions())
        for source in (self._ledger.entries(), extra, recorded):
            for entry in source:
                if entry.state is DeletionState.CANCELLED:
                    cancelled.setdefault(entry.request_id, entry)
                elif entry.state is not DeletionState.PENDING:
                    gone.setdefault(entry.target, entry)
        for entry in cancelled.values():
            outcome = self._reapply_cancellation(entry, dry_run)
            if outcome is not None:
                yield outcome
        # Tenants before workspaces before projects: the larger deletion includes the smaller.
        order = (DeletionKind.TENANT, DeletionKind.WORKSPACE, DeletionKind.PROJECT)
        for entry in sorted(gone.values(), key=lambda e: order.index(e.target.kind)):
            yield self._reapply_deletion(entry, dry_run)

    def _reapply_cancellation(self, entry: LedgerEntry, dry_run: bool) -> ReapplyOutcome | None:
        with self._uow.begin(entry.target.tenant_id) as uow:
            request = uow.lifecycle.get_deletion(entry.request_id)
            if request is None or request.state is not DeletionState.PENDING:
                return None
            if dry_run:
                return ReapplyOutcome(entry, Reapplied.WOULD_CANCEL)
            self._cancel(uow, request)
        return ReapplyOutcome(entry, Reapplied.CANCELLED)

    def _reapply_deletion(self, entry: LedgerEntry, dry_run: bool) -> ReapplyOutcome:
        target = entry.target
        with self._uow.begin(target.tenant_id) as uow:
            records = uow.lifecycle.preview(target, "").total_records
            request = uow.lifecycle.active_deletion(target)
        points = (
            self._index.count(target.tenant_id, target.workspace_id)
            if target.has_index_points
            else 0
        )
        found = ReapplyOutcome(
            entry,
            Reapplied.NOTHING_LEFT,
            records=records,
            index_points=points,
            had_files=self._objects.has_prefix(target.files_prefix),
        )
        if not (records or points or found.had_files or request):
            return found
        if dry_run:
            return replace(found, outcome=Reapplied.WOULD_DELETE)
        with self._uow.begin(target.tenant_id) as uow:
            if request is None:
                request = self._add(uow, target, DeletionOrigin.REAPPLY, timedelta(0))
            if not uow.lifecycle.lease_deletion(request.id, _WORKER, _LEASE):
                return replace(
                    found, outcome=Reapplied.FAILED, error="a worker is deleting it right now"
                )
        # The operator's runner has no time slice: it stops only when it is done or cannot go on.
        after = self._runner.run(target.tenant_id, request.id, _WORKER)
        if after is not None and after.state is DeletionState.COMPLETED:
            return replace(found, outcome=Reapplied.DELETED)
        problem = after.last_error if after is not None else None
        return replace(
            found,
            outcome=Reapplied.FAILED,
            error=problem or "something of it is still in use; run the command again",
        )
