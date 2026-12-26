"""Carries out a deletion, step by step, in a worker (ADR-031).

    stop -> files -> vectors -> rows -> verify -> completed

The order is what makes an interruption harmless. The rows go last, because they name what else
there is to remove; the request says which step it is at, and every step can be done again from
its start. Whatever is unavailable, the request keeps its place, the error is noted and a worker
tries again later. The request completes only when the files, the index and the database each
report that nothing is left.
"""

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, replace
from datetime import timedelta
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.lifecycle.ports import DeletionLedger, IndexPurge, ObjectStore
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import DomainError
from app.domain.lifecycle.models import DeletionRequest
from app.domain.vocabulary import DeletionState, DeletionStep, ExportState

logger = logging.getLogger(__name__)

_MAX_BACKOFF = timedelta(hours=1)


@dataclass(frozen=True, slots=True)
class RunnerSettings:
    lease: timedelta = timedelta(minutes=15)
    # After this long the request is handed back, so a large deletion does not keep a worker
    # from its other work. The next pass continues where this one stopped.
    slice: timedelta = timedelta(seconds=30)
    # Rows deleted per transaction, and objects per round.
    row_batch: int = 20_000
    object_batch: int = 1_000
    # How soon to look again while a worker still holds a job or an event of the target.
    busy_delay: timedelta = timedelta(seconds=10)
    # The first retry after an error; it doubles up to an hour.
    retry_delay: timedelta = timedelta(seconds=30)


class _BusyError(Exception):
    """Something of the target is still being worked on."""


class LeaseLostError(Exception):
    """Another worker has the request or the export now, or it is gone."""


def add_counts(counts: Mapping[str, Any], **removed: int | Mapping[str, int]) -> dict[str, Any]:
    """``counts`` with more files, index points or records of a table added."""
    total = dict(counts)
    for name, value in removed.items():
        if isinstance(value, Mapping):
            inner = dict(total.get(name, {}))
            for table, count in value.items():
                inner[table] = inner.get(table, 0) + count
            total[name] = inner
        else:
            total[name] = total.get(name, 0) + value
    return total


def describe(error: Exception) -> str:
    """An error as it is stored with a request or an export: what kind it was, and the message
    only when the application wrote it. A driver's message can quote data."""
    if isinstance(error, DomainError):
        return f"{type(error).__name__}: {error.detail}"[:500]
    return type(error).__name__


class DeletionRunner:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        objects: ObjectStore,
        index: IndexPurge,
        ledger: DeletionLedger,
        *,
        settings: RunnerSettings | None = None,
        clock: Clock = utc_now,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self._uow = uow
        self._objects = objects
        self._index = index
        self._ledger = ledger
        self._settings = settings or RunnerSettings()
        self._clock = clock
        self._monotonic = monotonic

    def run(self, tenant_id: UUID, request_id: UUID, worker_id: str) -> DeletionRequest | None:
        """Take a leased request as far as it goes in one slice, and give the lease back.
        Returns the request as it is then, or None when this worker does not hold it."""
        with self._uow.begin(tenant_id) as uow:
            request = uow.lifecycle.get_deletion(request_id)
        if request is None or request.lease_owner != worker_id:
            return None
        delay, problem = timedelta(0), None
        try:
            self._advance(request, worker_id)
        except LeaseLostError:
            logger.info("deletion.lease_lost deletion_id=%s", request_id)
        except _BusyError:
            delay = self._settings.busy_delay
        except Exception as error:
            # Nothing is lost: the request keeps its step and is tried again. The error is
            # stored with it, and an operator sees it in list-deletions.
            logger.exception(
                "deletion.failed deletion_id=%s step=%s", request_id, request.step.value
            )
            problem = describe(error)
            delay = min(self._settings.retry_delay * 2 ** min(request.attempts, 12), _MAX_BACKOFF)
        with self._uow.begin(tenant_id) as uow:
            # Changes nothing when another worker holds the lease by now.
            uow.lifecycle.release_deletion(request_id, worker_id, delay=delay, error=problem)
            return uow.lifecycle.get_deletion(request_id)

    # -------------------------------------------------------------------- steps
    def _advance(self, request: DeletionRequest, worker: str) -> None:
        deadline = self._monotonic() + self._settings.slice.total_seconds()
        if request.state is DeletionState.CANCELLED:
            self._record_cancellation(request, worker)
            return
        if request.state is DeletionState.PENDING:
            started = self._start(request, worker)
            if started is None:
                return
            request = started
        steps = {
            DeletionStep.STOP: self._stop,
            DeletionStep.FILES: self._files,
            DeletionStep.VECTORS: self._vectors,
            DeletionStep.ROWS: self._rows,
            DeletionStep.VERIFY: self._verify,
        }
        while request.state is DeletionState.RUNNING:
            request = steps[request.step](request, worker, deadline)
            if self._monotonic() >= deadline:
                return

    def _start(self, request: DeletionRequest, worker: str) -> DeletionRequest | None:
        """The end of the grace period. A database restored from a backup may hold a request that
        was cancelled after the backup was made; the ledger still knows, and it wins."""
        entry = self._ledger.read(request.id)
        if entry is not None and entry.state is DeletionState.CANCELLED:
            cancelled = replace(
                request, state=DeletionState.CANCELLED, cancelled_at=self._clock(),
                ledger_at=self._clock(),
            )  # fmt: skip
            with self._uow.begin(request.tenant_id) as uow:
                if not uow.lifecycle.save_deletion(cancelled, expected=DeletionState.PENDING):
                    raise LeaseLostError
                uow.lifecycle.set_status(request.target, request.previous_status)
            return None
        started = replace(request, state=DeletionState.RUNNING, started_at=self._clock())
        with self._uow.begin(request.tenant_id) as uow:
            saved = uow.lifecycle.save_deletion(
                started, expected=DeletionState.PENDING, held_by=worker
            )
            if not saved:
                # Cancelled a moment ago, or the lease went to another worker.
                raise LeaseLostError
            if uow.lifecycle.status_of(request.target) is not None:
                uow.activity.record(
                    actor=None,
                    action="deletion.started",
                    object_type="deletion_request",
                    object_id=request.id,
                    workspace_id=request.workspace_id,
                    project_id=request.project_id,
                    after={"kind": request.kind.value},
                )
        return started

    def _record_cancellation(self, request: DeletionRequest, worker: str) -> None:
        self._ledger.write(request.ledger_entry(DeletionState.CANCELLED))
        recorded = replace(request, ledger_at=self._clock())
        with self._uow.begin(request.tenant_id) as uow:
            uow.lifecycle.save_deletion(recorded, expected=request.state, held_by=worker)

    def _stop(self, request: DeletionRequest, worker: str, _: float) -> DeletionRequest:
        """Nothing new may start, and what runs must have ended, before anything is removed."""
        # Written before the first file goes: from here on, a restored database must delete the
        # target too, or it would describe files that no longer exist.
        self._ledger.write(request.ledger_entry(DeletionState.RUNNING))
        with self._uow.begin(request.tenant_id) as uow:
            uow.lifecycle.suspend_target_of(request.id)
            uow.lifecycle.stop_ingestion(request.target)
            uow.lifecycle.drop_pending_events(request.target)
            held = uow.lifecycle.leases(request.target)
        if held:
            raise _BusyError
        return self._to(request, worker, DeletionStep.FILES)

    def _files(self, request: DeletionRequest, worker: str, deadline: float) -> DeletionRequest:
        request, finished = self._sweep_files(request, worker, deadline)
        return self._to(request, worker, DeletionStep.VECTORS) if finished else request

    def _vectors(self, request: DeletionRequest, worker: str, _: float) -> DeletionRequest:
        return self._to(self._sweep_index(request, worker), worker, DeletionStep.ROWS)

    def _rows(self, request: DeletionRequest, worker: str, deadline: float) -> DeletionRequest:
        while True:
            with self._uow.begin(request.tenant_id) as uow:
                purged = uow.lifecycle.purge_rows(request.id, self._settings.row_batch)
                request = replace(
                    request, counts=add_counts(request.counts, records=purged.deleted)
                )
                self._save(uow, request, worker)
                if not uow.lifecycle.renew_deletion(request.id, worker, self._settings.lease):
                    raise LeaseLostError
            if purged.finished:
                # The database refuses this step while any row is left.
                return self._to(request, worker, DeletionStep.VERIFY)
            if self._monotonic() >= deadline:
                return request

    def _verify(self, request: DeletionRequest, worker: str, deadline: float) -> DeletionRequest:
        """Look once more in every store. Work that had started before the target was suspended
        may have written a file or a point late; with its rows gone, it can write no more."""
        with self._uow.begin(request.tenant_id) as uow:
            if uow.lifecycle.leases(request.target):
                # An export of the workspace that began while the project's rows were there.
                raise _BusyError
        request, finished = self._sweep_files(request, worker, deadline)
        if not finished:
            return request
        request = self._sweep_index(request, worker)
        now = self._clock()
        completed = replace(request, state=DeletionState.COMPLETED, finished_at=now, ledger_at=now)
        self._ledger.write(completed.ledger_entry(DeletionState.COMPLETED))
        with self._uow.begin(request.tenant_id) as uow:
            # The database checks again that no row of the target is left.
            self._save(uow, completed, worker)
            uow.lifecycle.record_completion(completed)
        logger.info("deletion.completed deletion_id=%s", request.id)
        return completed

    # ------------------------------------------------------------------ helpers
    def _sweep_files(
        self, request: DeletionRequest, worker: str, deadline: float
    ) -> tuple[DeletionRequest, bool]:
        with self._uow.begin(request.tenant_id) as uow:
            copies = uow.lifecycle.exports_containing(request.target)
        for export in copies:
            self._objects.delete(export.storage_key)
            if export.state is ExportState.READY:
                with self._uow.begin(request.tenant_id) as uow:
                    uow.lifecycle.withdraw_export(export.id)
                request = self._progress(request, worker, files=1)
        while True:
            removed = self._objects.delete_prefix(
                request.target.files_prefix, self._settings.object_batch
            )
            if removed == 0:
                return request, True
            request = self._progress(request, worker, files=removed)
            if self._monotonic() >= deadline:
                return request, False

    def _sweep_index(self, request: DeletionRequest, worker: str) -> DeletionRequest:
        if not request.target.has_index_points:
            return request
        while removed := self._index.purge(request.tenant_id, request.workspace_id):
            request = self._progress(request, worker, index_points=removed)
        return request

    def _progress(self, request: DeletionRequest, worker: str, **removed: int) -> DeletionRequest:
        request = replace(request, counts=add_counts(request.counts, **removed))
        with self._uow.begin(request.tenant_id) as uow:
            self._save(uow, request, worker)
            if not uow.lifecycle.renew_deletion(request.id, worker, self._settings.lease):
                raise LeaseLostError
        return request

    def _to(self, request: DeletionRequest, worker: str, step: DeletionStep) -> DeletionRequest:
        moved = replace(request, step=step)
        with self._uow.begin(request.tenant_id) as uow:
            self._save(uow, moved, worker)
            if not uow.lifecycle.renew_deletion(request.id, worker, self._settings.lease):
                raise LeaseLostError
        return moved

    @staticmethod
    def _save(uow: UnitOfWork, request: DeletionRequest, worker: str) -> None:
        saved = uow.lifecycle.save_deletion(request, expected=DeletionState.RUNNING, held_by=worker)
        if not saved:
            raise LeaseLostError
