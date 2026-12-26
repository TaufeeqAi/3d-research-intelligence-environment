"""How long operational and audit records are kept (ADR-031, SQ-3).

A command a scheduler runs. It removes what is past its period and nothing else: the files of
expired exports, records of old exports, delivered outbox events and old audit events. Research
data has no retention period here; people delete it. The records of deletions are always kept,
because a restored backup needs them.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Protocol
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.lifecycle.export import ExportRunner
from app.domain.lifecycle.models import DataExport

_BATCH = 10_000


@dataclass(frozen=True, slots=True)
class RetentionPeriods:
    # Delivered outbox events, and the records of exports whose file is gone.
    operational: timedelta = timedelta(days=30)
    audit: timedelta = timedelta(days=730)


@dataclass(frozen=True, slots=True)
class RetentionReport:
    dry_run: bool
    operational_before: datetime
    audit_before: datetime
    # What was removed, or with a dry run would be.
    expired_export_files: int
    export_records: int
    outbox_events: int
    audit_events: int
    # Expired files that could not be deleted now; the next run tries again.
    failed_export_files: int = 0

    def as_json(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "operational_before": self.operational_before.isoformat(),
            "audit_before": self.audit_before.isoformat(),
            "expired_export_files": self.expired_export_files,
            "failed_export_files": self.failed_export_files,
            "export_records": self.export_records,
            "outbox_events": self.outbox_events,
            "audit_events": self.audit_events,
        }


class RetentionStore(Protocol):
    """Old records of all tenants, on the schema owner's connection."""

    def expired_exports(self) -> list[DataExport]: ...
    def lease_export(self, export: DataExport, worker_id: str, lease: timedelta) -> bool: ...
    def count_old(self, *, operational_before: datetime, audit_before: datetime) -> dict[str, int]:
        """How many ``export_records``, ``outbox_events`` and ``audit_events`` are past their
        period."""
        ...

    def delete_export_records(self, before: datetime, limit: int) -> int: ...
    def delete_outbox_events(self, before: datetime, limit: int) -> int: ...
    def delete_audit_events(self, before: datetime, limit: int) -> Mapping[UUID, int]:
        """Deleted events per tenant."""
        ...

    def record_retention(self, tenant_id: UUID, removed: int, before: datetime) -> None:
        """An audit event that says how many events were removed, and up to when."""
        ...


class RetentionService:
    def __init__(
        self,
        store: RetentionStore,
        exports: ExportRunner,
        *,
        periods: RetentionPeriods,
        clock: Clock = utc_now,
    ) -> None:
        self._store = store
        self._exports = exports
        self._periods = periods
        self._clock = clock

    def apply(self, *, dry_run: bool) -> RetentionReport:
        now = self._clock()
        operational = now - self._periods.operational
        audit = now - self._periods.audit
        expired = self._store.expired_exports()
        if dry_run:
            old = self._store.count_old(operational_before=operational, audit_before=audit)
            return RetentionReport(
                dry_run=True,
                operational_before=operational,
                audit_before=audit,
                expired_export_files=len(expired),
                **old,
            )
        deleted_files = sum(self._expire(export) for export in expired)
        return RetentionReport(
            dry_run=False,
            operational_before=operational,
            audit_before=audit,
            expired_export_files=deleted_files,
            failed_export_files=len(expired) - deleted_files,
            export_records=self._all(self._store.delete_export_records, operational),
            outbox_events=self._all(self._store.delete_outbox_events, operational),
            audit_events=self._audit(audit),
        )

    def _expire(self, export: DataExport) -> bool:
        worker = "apply-retention"
        if not self._store.lease_export(export, worker, timedelta(minutes=5)):
            return False  # a worker is deleting it right now
        changed = self._exports.expire(export.tenant_id, export.id, worker)
        return changed is not None and changed.state is not export.state

    @staticmethod
    def _all(delete: Any, before: datetime) -> int:
        total = 0
        while removed := int(delete(before, _BATCH)):
            total += removed
        return total

    def _audit(self, before: datetime) -> int:
        removed: dict[UUID, int] = {}
        while batch := self._store.delete_audit_events(before, _BATCH):
            for tenant, count in batch.items():
                removed[tenant] = removed.get(tenant, 0) + count
        for tenant, count in removed.items():
            self._store.record_retention(tenant, count, before)
        return sum(removed.values())
