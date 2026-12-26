"""A worker that stops dead in the middle of one pipeline stage, to be killed there.

    python -m tests.support.stalled_worker DATABASE_URL OBJECT_ROOT WORKER_ID JOB_ID STAGE

It does everything the stage does, up to the last moment before the stage's transaction commits,
then prints ``stalled`` and waits. A test kills the process at that point: whatever the stage
wrote to object storage is there, whatever it wrote to the database is not.
"""

import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from uuid import UUID

from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.domain.ingestion.models import IngestionJob, next_stage
from app.domain.vocabulary import IngestionState
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.postgres.database import Database
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import (
    PostgresUnitOfWork,
    PostgresUnitOfWorkFactory,
)
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import Worker


class StallingUnitsOfWork(PostgresUnitOfWorkFactory):
    def __init__(self, database: Database, job_id: UUID, stage: IngestionState) -> None:
        super().__init__(database.engine)
        self._job_id = job_id
        self._after = next_stage(stage)

    @contextmanager
    def begin(self, tenant_id: UUID) -> Iterator[PostgresUnitOfWork]:
        with super().begin(tenant_id) as uow:
            save = uow.ingestion.save_job

            def save_then_stall(job: IngestionJob) -> IngestionJob | None:
                saved = save(job)
                if job.id == self._job_id and job.state is self._after:
                    sys.stdout.write("stalled\n")
                    sys.stdout.flush()
                    time.sleep(3600)
                return saved

            uow.ingestion.save_job = save_then_stall  # type: ignore[method-assign]
            yield uow


def main() -> None:
    database_url, object_root, worker_id, job_id, stage = sys.argv[1:]
    database = Database(database_url, pool_size=2)
    store = FilesystemBlobStore(Path(object_root))
    pipeline = IngestionPipeline(
        StallingUnitsOfWork(database, UUID(job_id), IngestionState(stage)),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        PdfLayoutParser(),
        BuiltinExtractor(),
        None,
        PipelineSettings(indexing_poll_seconds=0),
    )
    Worker(
        PostgresWorkQueue(database.engine), pipeline, worker_id=worker_id,
        lease_seconds=300, poll_seconds=0.05,
    ).run()  # fmt: skip


if __name__ == "__main__":
    main()
