"""The worker's loop over lifecycle work survives what goes wrong with one piece (ADR-031)."""

import os
import time
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

from app.application.lifecycle.export import ExportRunner, remove_unfinished
from app.application.lifecycle.ports import LifecycleQueue, LifecycleWork
from app.application.lifecycle.runner import DeletionRunner
from app.application.lifecycle.work import LifecycleWorker


class Queue:
    def __init__(self, *work: LifecycleWork) -> None:
        self._work = list(work)

    def claim(self, worker_id: str, lease_seconds: int) -> LifecycleWork | None:
        return self._work.pop(0) if self._work else None


class Broken:
    """Cannot even write down that it failed."""

    def run(self, *_: Any) -> None:
        raise RuntimeError("the database refused the update")


class Exports:
    def __init__(self) -> None:
        self.done: list[tuple[str, UUID]] = []

    def prepare(self, tenant_id: UUID, export_id: UUID, worker_id: str) -> None:
        self.done.append(("prepare", export_id))

    def expire(self, tenant_id: UUID, export_id: UUID, worker_id: str) -> None:
        self.done.append(("expire", export_id))


def test_a_deletion_that_cannot_be_recorded_does_not_stop_the_worker() -> None:
    export, expired = uuid4(), uuid4()
    exports = Exports()
    worker = LifecycleWorker(
        cast(
            LifecycleQueue,
            Queue(
                LifecycleWork("deletion", uuid4(), uuid4()),
                LifecycleWork("export", export, uuid4()),
                LifecycleWork("export_expiry", expired, uuid4()),
            ),
        ),
        cast(DeletionRunner, Broken()),
        cast(ExportRunner, exports),
        lease_seconds=60,
    )
    assert [worker.run_one("worker") for _ in range(4)] == [True, True, True, False]
    assert exports.done == [("prepare", export), ("expire", expired)]


def test_what_a_killed_worker_left_of_an_export_is_removed(tmp_path: Path) -> None:
    def folder(name: str, age_hours: float) -> Path:
        made = tmp_path / name
        made.mkdir()
        (made / "export.zip").write_bytes(b"papers")
        written = time.time() - age_hours * 3600
        for path in (made / "export.zip", made):
            os.utime(path, (written, written))
        return made

    abandoned = folder("research-export-old", 7)
    current = folder("research-export-new", 1)
    foreign = folder("something-else", 100)

    assert remove_unfinished(tmp_path) == 1
    assert not abandoned.exists()
    assert (current / "export.zip").read_bytes() == b"papers"
    assert foreign.exists()
