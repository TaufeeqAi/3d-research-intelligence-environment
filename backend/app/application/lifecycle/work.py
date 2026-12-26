"""The worker's share of the lifecycle: due deletions, exports and expired export files."""

import logging

from app.application.lifecycle.export import ExportRunner
from app.application.lifecycle.ports import LifecycleQueue
from app.application.lifecycle.runner import DeletionRunner

logger = logging.getLogger(__name__)


class LifecycleWorker:
    def __init__(
        self,
        queue: LifecycleQueue,
        deletions: DeletionRunner,
        exports: ExportRunner,
        *,
        lease_seconds: int,
    ) -> None:
        self._queue = queue
        self._deletions = deletions
        self._exports = exports
        self._lease_seconds = lease_seconds

    def run_one(self, worker_id: str) -> bool:
        """Take one due piece of work and bring it forward. False when nothing is due."""
        work = self._queue.claim(worker_id, self._lease_seconds)
        if work is None:
            return False
        try:
            if work.kind == "deletion":
                self._deletions.run(work.tenant_id, work.id, worker_id)
            elif work.kind == "export":
                self._exports.prepare(work.tenant_id, work.id, worker_id)
            else:
                self._exports.expire(work.tenant_id, work.id, worker_id)
        except Exception:
            # Not even the failure could be written down. The lease stays until it runs out, so
            # this piece comes back later and does not stop the worker from its other work.
            logger.exception("lifecycle.not_recorded work_kind=%s work_id=%s", work.kind, work.id)
        return True
