"""Outbox events that no attempt could deliver, for operators.

These functions work across tenants on the schema-owner connection. They show what an operator
needs to find the cause (the kind of event, the error, the ids) and never an event's payload.
"""

from typing import Any
from uuid import UUID

from sqlalchemy import Engine, text


def failed_events(engine: Engine, limit: int = 200) -> list[dict[str, Any]]:
    """The events that were given up, the oldest first."""
    with engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT id, tenant_id, workspace_id, event_type, aggregate_id, attempts, "
                "last_error, created_at, failed_at FROM outbox_events "
                "WHERE failed_at IS NOT NULL ORDER BY failed_at, id LIMIT :limit"
            ),
            {"limit": limit},
        ).mappings()
        return [
            {
                "event_id": str(row["id"]),
                "tenant_id": str(row["tenant_id"]),
                "workspace_id": str(row["workspace_id"]) if row["workspace_id"] else None,
                "event_type": row["event_type"],
                "aggregate_id": str(row["aggregate_id"]),
                "attempts": row["attempts"],
                "last_error": row["last_error"],
                "created_at": row["created_at"].isoformat(),
                "failed_at": row["failed_at"].isoformat(),
            }
            for row in rows
        ]


def requeue_failed_events(engine: Engine, event_id: UUID | None = None) -> int:
    """Queue one given-up event, or all of them, for delivery again. Returns how many."""
    with engine.begin() as connection:
        updated = connection.execute(
            text(
                "UPDATE outbox_events SET failed_at = NULL, attempts = 0, available_at = NULL "
                "WHERE failed_at IS NOT NULL AND (CAST(:id AS uuid) IS NULL OR id = :id)"
            ),
            {"id": event_id},
        )
        return int(updated.rowcount)
