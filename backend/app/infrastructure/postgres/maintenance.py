"""Operator access to the records of every tenant: deletions, and what retention removes
(ADR-031).

These functions need the connection that owns the schema. The application role can neither read
across tenants nor delete an audit event.
"""

from collections.abc import Iterator, Mapping
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import ColumnElement, Engine, Table, and_, delete, func, insert, select, text

from app.domain.common.ids import new_id
from app.domain.lifecycle.models import DataExport, DeletionRequest
from app.domain.vocabulary import ActorKind, ExportState
from app.infrastructure.postgres.mapping import to_model
from app.infrastructure.postgres.repositories.lifecycle import PostgresLifecycleRepository
from app.infrastructure.postgres.tables.governance import audit_events, outbox_events
from app.infrastructure.postgres.tables.lifecycle import data_exports, deletion_requests

_FINISHED_EXPORTS = (ExportState.EXPIRED.value, ExportState.FAILED.value)


class PostgresLifecycleMaintenance:
    def __init__(self, owner_engine: Engine) -> None:
        self._engine = owner_engine

    # ---------------------------------------------------------------- deletions
    def all_deletions(self) -> Iterator[DeletionRequest]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(deletion_requests).order_by(
                    deletion_requests.c.requested_at, deletion_requests.c.id
                )
            ).all()
        return (to_model(DeletionRequest, row) for row in rows)

    # ---------------------------------------------------------------- retention
    def expired_exports(self) -> list[DataExport]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                select(data_exports)
                .where(
                    data_exports.c.state == ExportState.READY.value,
                    data_exports.c.expires_at <= func.now(),
                )
                .order_by(data_exports.c.id)
            )
            return [to_model(DataExport, row) for row in rows]

    def lease_export(self, export: DataExport, worker_id: str, lease: timedelta) -> bool:
        with self._engine.begin() as connection:
            repository = PostgresLifecycleRepository(connection, export.tenant_id)
            return repository.lease_export(export.id, worker_id, lease)

    @staticmethod
    def _old_exports(before: datetime) -> ColumnElement[bool]:
        return and_(
            data_exports.c.state.in_(_FINISHED_EXPORTS), data_exports.c.finished_at < before
        )

    @staticmethod
    def _old_events(before: datetime) -> ColumnElement[bool]:
        # An event that was never delivered has no processed_at and is never removed.
        return outbox_events.c.processed_at < before

    def count_old(self, *, operational_before: datetime, audit_before: datetime) -> dict[str, int]:
        conditions: dict[str, tuple[Table, ColumnElement[bool]]] = {
            "export_records": (data_exports, self._old_exports(operational_before)),
            "outbox_events": (outbox_events, self._old_events(operational_before)),
            "audit_events": (audit_events, audit_events.c.created_at < audit_before),
        }
        with self._engine.connect() as connection:
            return {
                name: int(
                    connection.execute(
                        select(func.count()).select_from(table).where(where)
                    ).scalar_one()
                )
                for name, (table, where) in conditions.items()
            }

    def _delete(self, table: Table, where: ColumnElement[bool], limit: int) -> int:
        batch = select(table.c.id).where(where).limit(limit).scalar_subquery()
        with self._engine.begin() as connection:
            return int(connection.execute(delete(table).where(table.c.id.in_(batch))).rowcount)

    def delete_export_records(self, before: datetime, limit: int) -> int:
        return self._delete(data_exports, self._old_exports(before), limit)

    def delete_outbox_events(self, before: datetime, limit: int) -> int:
        return self._delete(outbox_events, self._old_events(before), limit)

    def delete_audit_events(self, before: datetime, limit: int) -> Mapping[UUID, int]:
        with self._engine.begin() as connection:
            rows = connection.execute(
                text("SELECT event_tenant_id, removed FROM purge_audit_events(:before, :limit)"),
                {"before": before, "limit": limit},
            )
            return {row.event_tenant_id: int(row.removed) for row in rows}

    def record_retention(self, tenant_id: UUID, removed: int, before: datetime) -> None:
        with self._engine.begin() as connection:
            connection.execute(
                insert(audit_events).values(
                    id=new_id(),
                    tenant_id=tenant_id,
                    actor_kind=ActorKind.SYSTEM.value,
                    action="retention.applied",
                    object_type="audit_trail",
                    object_id=tenant_id,
                    after_summary={"events_removed": removed, "older_than": before.isoformat()},
                )
            )
