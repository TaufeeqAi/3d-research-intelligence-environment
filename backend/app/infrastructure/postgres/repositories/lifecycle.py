"""Deletion requests, exports, and the database's governed purge (ADR-031).

Unlike the other repositories this one names the tenant in every statement. Operator commands
run it on the owner's connection, which row-level security does not confine.
"""

from collections.abc import Collection, Mapping
from datetime import timedelta
from typing import Any
from uuid import UUID

from sqlalchemy import (
    ColumnElement,
    Connection,
    Engine,
    Row,
    String,
    Table,
    and_,
    cast,
    delete,
    func,
    insert,
    or_,
    select,
    text,
    update,
)

from app.application.lifecycle.ports import LifecycleWork, PurgedRows
from app.domain.common.ids import new_id
from app.domain.lifecycle.models import (
    DataExport,
    DeletionPreview,
    DeletionRequest,
    LifecycleTarget,
    RecordGroup,
)
from app.domain.vocabulary import (
    ActorKind,
    DeletionKind,
    DeletionState,
    ExportState,
    IngestionState,
    RecordStatus,
    RunStatus,
)
from app.infrastructure.postgres.lifecycle_catalog import group_counts
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.extraction import extraction_runs
from app.infrastructure.postgres.tables.governance import (
    UNFINISHED_INGESTION_STATES,
    audit_events,
    ingestion_jobs,
    outbox_events,
)
from app.infrastructure.postgres.tables.identity import (
    project_papers,
    projects,
    tenants,
    workspaces,
)
from app.infrastructure.postgres.tables.lifecycle import data_exports, deletion_requests

_UNFINISHED_JOB = text(f"ingestion_jobs.state IN ({UNFINISHED_INGESTION_STATES})")
_ACTIVE = (DeletionState.PENDING.value, DeletionState.RUNNING.value)
# What progress may change on a request; the database refuses everything else anyway.
_PROGRESS = (
    "state", "step", "counts", "cancelled_by", "cancelled_at", "started_at", "finished_at",
    "ledger_at",
)  # fmt: skip
_EXPORT_PROGRESS = (
    "state", "counts", "missing_files", "sha256", "size_bytes", "error", "attempts",
    "available_at", "finished_at", "expires_at",
)  # fmt: skip


def _request(row: Row[Any]) -> DeletionRequest:
    return to_model(DeletionRequest, row)


def _export(row: Row[Any]) -> DataExport:
    return to_model(DataExport, row)


class PostgresLifecycleRepository:
    def __init__(self, connection: Connection, tenant_id: UUID) -> None:
        self._connection = connection
        self._tenant_id = tenant_id

    # ------------------------------------------------------------------ targets
    def _row_of(self, target: LifecycleTarget) -> tuple[Table, ColumnElement[bool]]:
        if target.kind is DeletionKind.TENANT:
            return tenants, tenants.c.id == self._tenant_id
        if target.kind is DeletionKind.WORKSPACE:
            return workspaces, and_(
                workspaces.c.tenant_id == self._tenant_id, workspaces.c.id == target.workspace_id
            )
        return projects, and_(
            projects.c.tenant_id == self._tenant_id,
            projects.c.workspace_id == target.workspace_id,
            projects.c.id == target.project_id,
        )

    def status_of(self, target: LifecycleTarget) -> RecordStatus | None:
        table, where = self._row_of(target)
        status = self._connection.execute(select(table.c.status).where(where)).scalar_one_or_none()
        return RecordStatus(status) if status is not None else None

    def set_status(self, target: LifecycleTarget, status: RecordStatus) -> None:
        table, where = self._row_of(target)
        self._connection.execute(update(table).where(where).values(status=status.value))

    def suspend_target_of(self, request_id: UUID) -> None:
        self._connection.execute(
            text("SELECT suspend_deletion_target(:request)"), {"request": request_id}
        )

    def tenant_name(self) -> str | None:
        return self._connection.execute(
            select(tenants.c.name).where(tenants.c.id == self._tenant_id)
        ).scalar_one_or_none()

    def _table_counts(self, target: LifecycleTarget) -> dict[str, int]:
        rows = self._connection.execute(
            text("SELECT table_name, row_count FROM deletion_preview(:kind, :workspace, :project)"),
            {
                "kind": target.kind.value,
                "workspace": target.workspace_id,
                "project": target.project_id,
            },
        )
        return {row.table_name: int(row.row_count) for row in rows}

    def preview(self, target: LifecycleTarget, name: str) -> DeletionPreview:
        tables = self._table_counts(target)
        kept: dict[RecordGroup, int] = {}
        if target.kind is DeletionKind.PROJECT:
            papers = self._connection.execute(
                select(func.count()).where(
                    project_papers.c.tenant_id == self._tenant_id,
                    project_papers.c.project_id == target.project_id,
                )
            ).scalar_one()
            kept = {RecordGroup.PAPERS: int(papers)}
        return DeletionPreview(
            target=target,
            name=name,
            removed=group_counts(tables),
            kept=kept,
            total_records=sum(tables.values()),
        )

    def _in_scope(self, table: Table, target: LifecycleTarget) -> ColumnElement[bool]:
        """Rows of a workspace-owned table that belong to a workspace or a tenant."""
        where = table.c.tenant_id == self._tenant_id
        if target.workspace_id is not None:
            where = and_(where, table.c.workspace_id == target.workspace_id)
        return where

    def _events_of(self, target: LifecycleTarget) -> ColumnElement[bool]:
        where = self._in_scope(outbox_events, target)
        if target.project_id is not None:
            project = outbox_events.c.payload["project_id"].astext
            where = and_(where, project == cast(target.project_id, String))
        return where

    def stop_ingestion(self, target: LifecycleTarget) -> int:
        if target.kind is DeletionKind.PROJECT:
            return 0  # ingestion reads papers into the workspace library, which stays
        stopped = self._connection.execute(
            update(ingestion_jobs)
            .where(self._in_scope(ingestion_jobs, target), _UNFINISHED_JOB)
            # The lease stays: its worker cannot save the job any more, but may be in the middle
            # of a stage and store one more file. ``leases`` waits for it.
            .values(state=IngestionState.CANCELLED.value, finished_at=func.now())
        ).rowcount
        # The extraction of a cancelled job has nobody left to finish it.
        self._connection.execute(
            update(extraction_runs)
            .where(
                self._in_scope(extraction_runs, target),
                extraction_runs.c.status == RunStatus.RUNNING.value,
            )
            .values(
                status=RunStatus.CANCELLED.value,
                finished_at=func.now(),
                error={"message": "the ingestion job was cancelled"},
            )
        )
        return int(stopped)

    def drop_pending_events(self, target: LifecycleTarget) -> int:
        dropped = self._connection.execute(
            delete(outbox_events).where(
                self._events_of(target),
                or_(
                    outbox_events.c.lease_expires_at.is_(None),
                    outbox_events.c.lease_expires_at <= func.now(),
                ),
            )
        )
        return int(dropped.rowcount)

    def leases(self, target: LifecycleTarget) -> int:
        exports = self._in_scope(data_exports, target)
        if target.project_id is not None:
            exports = and_(
                exports,
                or_(
                    data_exports.c.project_id == target.project_id,
                    data_exports.c.project_id.is_(None),
                ),
            )
        held = [
            (outbox_events, self._events_of(target)),
            (data_exports, exports),
        ]
        if target.kind is not DeletionKind.PROJECT:
            # A job that completed keeps its last lease, and nobody works on it any more.
            stopped = ingestion_jobs.c.state == IngestionState.CANCELLED.value
            held.append((ingestion_jobs, and_(self._in_scope(ingestion_jobs, target), stopped)))
        return sum(
            int(
                self._connection.execute(
                    select(func.count()).where(where, table.c.lease_expires_at > func.now())
                ).scalar_one()
            )
            for table, where in held
        )

    # ----------------------------------------------------------------- deletions
    def add_deletion(self, request: DeletionRequest) -> DeletionRequest:
        row = self._connection.execute(
            insert(deletion_requests)
            .values(
                id=request.id,
                tenant_id=self._tenant_id,
                organization_id=request.organization_id,
                workspace_id=request.workspace_id,
                project_id=request.project_id,
                kind=request.kind.value,
                origin=request.origin.value,
                requested_by=request.requested_by,
                requested_at=request.requested_at,
                execute_after=request.execute_after,
                previous_status=request.previous_status.value,
            )
            .returning(deletion_requests)
        ).one()
        return _request(row)

    def _where_request(self, request_id: UUID) -> ColumnElement[bool]:
        return and_(
            deletion_requests.c.tenant_id == self._tenant_id, deletion_requests.c.id == request_id
        )

    def get_deletion(self, request_id: UUID) -> DeletionRequest | None:
        row = self._connection.execute(
            select(deletion_requests).where(self._where_request(request_id))
        ).one_or_none()
        return _request(row) if row else None

    def active_deletion(self, target: LifecycleTarget) -> DeletionRequest | None:
        row = self._connection.execute(
            select(deletion_requests).where(
                deletion_requests.c.tenant_id == self._tenant_id,
                deletion_requests.c.kind == target.kind.value,
                deletion_requests.c.workspace_id.is_not_distinct_from(target.workspace_id),
                deletion_requests.c.project_id.is_not_distinct_from(target.project_id),
                deletion_requests.c.state.in_(_ACTIVE),
            )
        ).one_or_none()
        return _request(row) if row else None

    def list_deletions(
        self,
        *,
        workspace_id: UUID | None = None,
        organization_ids: Collection[UUID] | None = None,
        limit: int = 100,
    ) -> list[DeletionRequest]:
        statement = select(deletion_requests).where(
            deletion_requests.c.tenant_id == self._tenant_id
        )
        if workspace_id is not None:
            statement = statement.where(deletion_requests.c.workspace_id == workspace_id)
        if organization_ids is not None:
            statement = statement.where(
                deletion_requests.c.organization_id.in_(list(organization_ids))
            )
        rows = self._connection.execute(
            statement.order_by(deletion_requests.c.requested_at.desc()).limit(limit)
        )
        return [_request(row) for row in rows]

    def save_deletion(
        self, request: DeletionRequest, *, expected: DeletionState, held_by: str | None = None
    ) -> bool:
        values = to_values(request, deletion_requests)
        statement = (
            update(deletion_requests)
            .where(self._where_request(request.id), deletion_requests.c.state == expected.value)
            .values({name: values[name] for name in _PROGRESS})
        )
        if held_by is not None:
            statement = statement.where(deletion_requests.c.lease_owner == held_by)
        return self._connection.execute(statement).rowcount == 1

    def release_deletion(
        self, request_id: UUID, worker_id: str, *, delay: timedelta, error: str | None
    ) -> None:
        self._connection.execute(
            update(deletion_requests)
            .where(self._where_request(request_id), deletion_requests.c.lease_owner == worker_id)
            .values(
                lease_owner=None,
                lease_expires_at=None,
                available_at=func.now() + delay,
                last_error=error,
                attempts=deletion_requests.c.attempts + (1 if error is not None else 0),
            )
        )

    def renew_deletion(self, request_id: UUID, worker_id: str, lease: timedelta) -> bool:
        renewed = self._connection.execute(
            update(deletion_requests)
            .where(self._where_request(request_id), deletion_requests.c.lease_owner == worker_id)
            .values(lease_expires_at=func.now() + lease)
        )
        return renewed.rowcount == 1

    def lease_deletion(self, request_id: UUID, worker_id: str, lease: timedelta) -> bool:
        """Take the lease of one named request, unless somebody holds it."""
        leased = self._connection.execute(
            update(deletion_requests)
            .where(
                self._where_request(request_id),
                or_(
                    deletion_requests.c.lease_expires_at.is_(None),
                    deletion_requests.c.lease_expires_at < func.now(),
                ),
            )
            .values(lease_owner=worker_id, lease_expires_at=func.now() + lease)
        )
        return leased.rowcount == 1

    def purge_rows(self, request_id: UUID, limit: int) -> PurgedRows:
        outcome: Mapping[str, Any] = self._connection.execute(
            text("SELECT purge_rows(:request, :limit)"), {"request": request_id, "limit": limit}
        ).scalar_one()
        return PurgedRows(
            {str(table): int(count) for table, count in outcome["deleted"].items()},
            bool(outcome["finished"]),
        )

    def remaining(self, request_id: UUID) -> dict[str, int]:
        left: Mapping[str, Any] = self._connection.execute(
            text("SELECT purge_remaining(:request)"), {"request": request_id}
        ).scalar_one()
        return {str(table): int(count) for table, count in left.items()}

    def record_completion(self, request: DeletionRequest) -> None:
        if self.tenant_name() is None:
            return
        self._connection.execute(
            insert(audit_events).values(
                id=new_id(),
                tenant_id=self._tenant_id,
                workspace_id=request.workspace_id,
                project_id=request.project_id,
                actor_kind=ActorKind.SYSTEM.value,
                action="deletion.completed",
                object_type="deletion_request",
                object_id=request.id,
                after_summary={"kind": request.kind.value, "counts": dict(request.counts)},
            )
        )

    # ------------------------------------------------------------------- exports
    def _where_export(self, export_id: UUID) -> ColumnElement[bool]:
        return and_(data_exports.c.tenant_id == self._tenant_id, data_exports.c.id == export_id)

    def add_export(self, export: DataExport) -> None:
        values = to_values(export, data_exports) | {"available_at": func.now()}
        self._connection.execute(insert(data_exports).values(values))

    def get_export(self, export_id: UUID) -> DataExport | None:
        row = self._connection.execute(
            select(data_exports).where(self._where_export(export_id))
        ).one_or_none()
        return _export(row) if row else None

    def list_exports(self, workspace_id: UUID, *, limit: int = 100) -> list[DataExport]:
        rows = self._connection.execute(
            select(data_exports)
            .where(
                data_exports.c.tenant_id == self._tenant_id,
                data_exports.c.workspace_id == workspace_id,
            )
            .order_by(data_exports.c.id.desc())
            .limit(limit)
        )
        return [_export(row) for row in rows]

    def save_export(self, export: DataExport, *, held_by: str) -> bool:
        values = to_values(export, data_exports)
        changes = {name: values[name] for name in _EXPORT_PROGRESS}
        if export.state is not ExportState.RUNNING:
            changes |= {"lease_owner": None, "lease_expires_at": None}
        saved = self._connection.execute(
            update(data_exports)
            .where(
                self._where_export(export.id),
                data_exports.c.lease_owner == held_by,
                # A deletion waits for the lease and no longer. What a stalled worker brings
                # afterwards may hold records that are gone by now.
                data_exports.c.lease_expires_at > func.now(),
            )
            .values(changes)
        )
        return saved.rowcount == 1

    def exports_containing(self, target: LifecycleTarget) -> list[DataExport]:
        if target.project_id is None:
            return []
        rows = self._connection.execute(
            select(data_exports).where(
                self._in_scope(data_exports, target),
                data_exports.c.project_id.is_(None),
                data_exports.c.state != ExportState.EXPIRED.value,
            )
        )
        return [_export(row) for row in rows]

    def withdraw_export(self, export_id: UUID) -> None:
        self._connection.execute(
            update(data_exports)
            .where(self._where_export(export_id), data_exports.c.state == ExportState.READY.value)
            .values(state=ExportState.EXPIRED.value, lease_owner=None, lease_expires_at=None)
        )

    def lease_export(self, export_id: UUID, worker_id: str, lease: timedelta) -> bool:
        """Take the lease of one named export, unless somebody holds it."""
        leased = self._connection.execute(
            update(data_exports)
            .where(
                self._where_export(export_id),
                or_(
                    data_exports.c.lease_expires_at.is_(None),
                    data_exports.c.lease_expires_at < func.now(),
                ),
            )
            .values(lease_owner=worker_id, lease_expires_at=func.now() + lease)
        )
        return leased.rowcount == 1

    def renew_export(self, export_id: UUID, worker_id: str, lease: timedelta) -> bool:
        renewed = self._connection.execute(
            update(data_exports)
            .where(self._where_export(export_id), data_exports.c.lease_owner == worker_id)
            .values(lease_expires_at=func.now() + lease)
        )
        return renewed.rowcount == 1


class PostgresLifecycleQueue:
    """Finds due deletions and exports across tenants; returns identifiers and a lease only."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def claim(self, worker_id: str, lease_seconds: int) -> LifecycleWork | None:
        with self._engine.begin() as connection:
            row = connection.execute(
                text(
                    "SELECT work_kind, work_id, work_tenant_id "
                    "FROM claim_lifecycle_work(:worker, :lease)"
                ),
                {"worker": worker_id, "lease": lease_seconds},
            ).one_or_none()
        if row is None or row.work_id is None:
            return None
        return LifecycleWork(row.work_kind, row.work_id, row.work_tenant_id)
