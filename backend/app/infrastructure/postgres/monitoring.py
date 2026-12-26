"""Numbers about the work queues and the database server, for metrics.

The queues belong to tenants and the application role sees one tenant at a time, so counting
them goes through the SECURITY DEFINER function ``work_queue_statistics``, as claiming work
does. It returns totals by state and event type: no identifier, no tenant, no payload.
"""

from dataclasses import dataclass

from sqlalchemy import NullPool, create_engine, text


@dataclass(frozen=True, slots=True)
class QueueCount:
    # "ingestion_jobs", counted by state, or "outbox_events" and "outbox_events_given_up",
    # counted by event type.
    queue: str
    label: str
    waiting: int
    # Those that have failed at least once.
    failing: int
    # Seconds the oldest has waited: a job since a worker could take it, an event since it was
    # written. None when nothing is waiting for a worker.
    oldest_seconds: float | None


@dataclass(frozen=True, slots=True)
class ServerNumbers:
    connections: int
    connection_limit: int
    deadlocks: int
    rollbacks: int


class PostgresMonitor:
    """Connects for each reading, outside the application's pool: the numbers matter most when
    that pool is exhausted, and a reading must neither wait for it nor take from it."""

    def __init__(self, url: str) -> None:
        self._engine = create_engine(
            url,
            poolclass=NullPool,
            connect_args={"connect_timeout": 5, "options": "-c statement_timeout=5000"},
        )

    def queues(self) -> list[QueueCount]:
        with self._engine.connect() as connection:
            rows = connection.execute(
                text(
                    "SELECT queue, label, waiting, failing, oldest_seconds "
                    "FROM work_queue_statistics()"
                )
            ).all()
        return [
            QueueCount(row.queue, row.label, row.waiting, row.failing, row.oldest_seconds)
            for row in rows
        ]

    def server(self) -> ServerNumbers:
        with self._engine.connect() as connection:
            row = connection.execute(
                text(
                    "SELECT (SELECT coalesce(sum(numbackends), 0) FROM pg_stat_database)"
                    "         AS connections,"
                    "       current_setting('max_connections')::integer AS connection_limit,"
                    "       deadlocks, xact_rollback"
                    " FROM pg_stat_database WHERE datname = current_database()"
                )
            ).one()
        return ServerNumbers(
            connections=int(row.connections),
            connection_limit=row.connection_limit,
            deadlocks=int(row.deadlocks),
            rollbacks=int(row.xact_rollback),
        )

    def size_bytes(self) -> int:
        with self._engine.connect() as connection:
            size = connection.execute(text("SELECT pg_database_size(current_database())"))
            return int(size.scalar_one())
