from collections.abc import Iterator
from contextlib import contextmanager
from uuid import UUID

from sqlalchemy import Connection, Engine, insert, select, text, update

from app.application.observation import TRACEPARENT
from app.application.ports import ClaimedJob, OutboxDelivery, OutboxMessage
from app.core.telemetry import current_traceparent
from app.domain.ingestion.models import IngestionJob
from app.domain.vocabulary import IngestionState
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.outages import outages_reported
from app.infrastructure.postgres.tables.governance import (
    UNFINISHED_INGESTION_STATES,
    ingestion_jobs,
    outbox_events,
)

_UNFINISHED = text(f"ingestion_jobs.state IN ({UNFINISHED_INGESTION_STATES})")


class PostgresIngestionRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def add_job(self, job: IngestionJob) -> None:
        values = to_values(job, ingestion_jobs)
        traceparent = current_traceparent()
        if traceparent is not None:
            # The worker that runs the job continues the trace of this request (ADR-015).
            values["options"] = {**values["options"], TRACEPARENT: traceparent}
        self._connection.execute(insert(ingestion_jobs).values(values))

    def get_job(self, workspace_id: UUID, job_id: UUID) -> IngestionJob | None:
        row = self._connection.execute(
            select(ingestion_jobs).where(
                ingestion_jobs.c.workspace_id == workspace_id, ingestion_jobs.c.id == job_id
            )
        ).one_or_none()
        return to_model(IngestionJob, row) if row else None

    def get_job_any_workspace(self, job_id: UUID) -> IngestionJob | None:
        row = self._connection.execute(
            select(ingestion_jobs).where(ingestion_jobs.c.id == job_id)
        ).one_or_none()
        return to_model(IngestionJob, row) if row else None

    def list_jobs(
        self,
        workspace_id: UUID,
        *,
        state: IngestionState | None,
        paper_version_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[IngestionJob]:
        statement = select(ingestion_jobs).where(ingestion_jobs.c.workspace_id == workspace_id)
        if state is not None:
            statement = statement.where(ingestion_jobs.c.state == state.value)
        if paper_version_id is not None:
            statement = statement.where(ingestion_jobs.c.paper_version_id == paper_version_id)
        rows = self._connection.execute(
            statement.order_by(ingestion_jobs.c.id.desc()).limit(limit).offset(offset)
        )
        return [to_model(IngestionJob, row) for row in rows]

    def unfinished_job_for_version(self, paper_version_id: UUID) -> IngestionJob | None:
        row = self._connection.execute(
            select(ingestion_jobs).where(
                ingestion_jobs.c.paper_version_id == paper_version_id, _UNFINISHED
            )
        ).one_or_none()
        return to_model(IngestionJob, row) if row else None

    def save_job(self, job: IngestionJob) -> IngestionJob | None:
        values = to_values(job, ingestion_jobs)
        for column in ("id", "tenant_id", "workspace_id", "created_at", "created_by"):
            values.pop(column)
        row = self._connection.execute(
            update(ingestion_jobs)
            .where(ingestion_jobs.c.id == job.id, ingestion_jobs.c.row_version == job.row_version)
            .values(values)
            .returning(ingestion_jobs)
        ).one_or_none()
        return to_model(IngestionJob, row) if row else None

    def outbox_delivery(self, event_id: UUID) -> OutboxDelivery | None:
        row = self._connection.execute(
            select(
                outbox_events.c.processed_at, outbox_events.c.failed_at, outbox_events.c.last_error
            ).where(outbox_events.c.id == event_id)
        ).one_or_none()
        if row is None:
            return None
        if row.processed_at is not None:
            return OutboxDelivery.DELIVERED
        if row.failed_at is not None:
            return OutboxDelivery.GIVEN_UP
        return OutboxDelivery.PENDING if row.last_error is None else OutboxDelivery.RETRYING

    def requeue_event(self, event_id: UUID) -> bool:
        updated = self._connection.execute(
            update(outbox_events)
            .where(outbox_events.c.id == event_id, outbox_events.c.failed_at.is_not(None))
            .values(failed_at=None, attempts=0, available_at=None)
        )
        return bool(updated.rowcount)


class PostgresWorkQueue:
    """Finds work across tenants through the SECURITY DEFINER functions of the schema.

    Each function returns identifiers and leases only; the work itself is then done in a
    unit of work scoped to the tenant the identifiers belong to.
    """

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def _begin(self) -> Iterator[Connection]:
        with outages_reported(), self._engine.begin() as connection:
            yield connection

    def claim_job(self, worker_id: str, lease_seconds: int) -> ClaimedJob | None:
        with self._begin() as connection:
            row = connection.execute(
                text(
                    "SELECT job_id, job_tenant_id, job_workspace_id "
                    "FROM claim_ingestion_job(:worker, :lease)"
                ),
                {"worker": worker_id, "lease": lease_seconds},
            ).one_or_none()
        if row is None or row.job_id is None:
            return None
        return ClaimedJob(row.job_id, row.job_tenant_id, row.job_workspace_id)

    def claim_events(self, worker_id: str, limit: int, lease_seconds: int) -> list[OutboxMessage]:
        with self._begin() as connection:
            rows = connection.execute(
                text(
                    "SELECT id, tenant_id, workspace_id, event_type, aggregate_type, "
                    "aggregate_id, payload, attempts, created_at "
                    "FROM claim_outbox_events(:worker, :limit, :lease)"
                ),
                {"worker": worker_id, "limit": limit, "lease": lease_seconds},
            ).all()
        return [
            OutboxMessage(
                id=row.id,
                tenant_id=row.tenant_id,
                workspace_id=row.workspace_id,
                event_type=row.event_type,
                aggregate_type=row.aggregate_type,
                aggregate_id=row.aggregate_id,
                payload=row.payload or {},
                attempts=row.attempts,
                created_at=row.created_at,
            )
            for row in rows
        ]

    def complete_event(self, event_id: UUID, worker_id: str, error: str | None) -> None:
        with self._begin() as connection:
            connection.execute(
                text("SELECT complete_outbox_event(:id, :worker, :error)"),
                {"id": event_id, "worker": worker_id, "error": error},
            )

    def fail_event(
        self, event_id: UUID, worker_id: str, error: str, *, transient: bool, max_attempts: int
    ) -> bool:
        with self._begin() as connection:
            return bool(
                connection.execute(
                    text("SELECT fail_outbox_event(:id, :worker, :error, :transient, :limit)"),
                    {
                        "id": event_id,
                        "worker": worker_id,
                        "error": error,
                        "transient": transient,
                        "limit": max_attempts,
                    },
                ).scalar_one()
            )

    def extend_lease(self, job_id: UUID, worker_id: str, lease_seconds: int) -> bool:
        with self._begin() as connection:
            return bool(
                connection.execute(
                    text("SELECT extend_job_lease(:job, :worker, :lease)"),
                    {"job": job_id, "worker": worker_id, "lease": lease_seconds},
                ).scalar_one()
            )

    def release(self, worker_id: str, *, interrupted: bool = False) -> int:
        with self._begin() as connection:
            return int(
                connection.execute(
                    text("SELECT release_worker_leases(:worker, :interrupted)"),
                    {"worker": worker_id, "interrupted": interrupted},
                ).scalar_one()
            )
