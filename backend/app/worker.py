"""The ingestion worker: runs ingestion jobs and relays outbox events.

    uv run python -m app.worker            # run until stopped (Ctrl+C or SIGTERM)
    uv run python -m app.worker --drain    # run until no work is left, then exit
    uv run python -m app.worker --once     # one pass: at most one job and one event batch

Several workers can run side by side; leases in the database keep them from taking the same
job or event, and an expired lease lets another worker continue the work.
"""

import argparse
import os
import signal
import socket
import threading
from collections.abc import Callable, Mapping, Sequence
from types import FrameType

from app import __version__
from app.application.graph.projection import ENTITY_EVENTS, REVIEWED_EVENT, GraphProjector
from app.application.graphrag.indexer import GraphRagIndexer
from app.application.ingestion.pipeline import IngestionPipeline
from app.application.ports import OutboxMessage, WorkQueue
from app.application.retrieval.indexing import INGESTED_EVENT
from app.composition import (
    blob_store_factory,
    graph_stack,
    graphrag_stack,
    ingestion_pipeline,
    model_stack,
    retrieval_stack,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.domain.graphrag.models import BUILD_REQUESTED
from app.infrastructure.postgres.database import Database
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory

logger = get_logger(__name__)

type EventHandler = Callable[[OutboxMessage], None]

EVENT_BATCH = 50
EVENT_LEASE_SECONDS = 60


class Worker:
    def __init__(
        self,
        queue: WorkQueue,
        pipeline: IngestionPipeline,
        *,
        worker_id: str,
        lease_seconds: int,
        poll_seconds: float,
        handlers: Mapping[str, EventHandler] | None = None,
    ) -> None:
        self._queue = queue
        self._pipeline = pipeline
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._poll_seconds = poll_seconds
        # Projections subscribe here: the search index and the knowledge graph. An event
        # without a handler has nobody to deliver to and is marked processed.
        self._handlers = dict(handlers or {})
        self._stopping = threading.Event()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def stop(self) -> None:
        self._stopping.set()

    def run_once(self) -> bool:
        """One pass over both queues. True if anything was done."""
        did_events = self.relay_events()
        did_job = self.run_job()
        return did_events or did_job

    def run_job(self) -> bool:
        claimed = self._queue.claim_job(self._worker_id, self._lease_seconds)
        if claimed is None:
            return False
        logger.info("ingestion.job_claimed", job_id=str(claimed.job_id))
        job = self._pipeline.process(claimed, self._worker_id)
        logger.info(
            "ingestion.job_released",
            job_id=str(claimed.job_id),
            state=job.state.value if job else "lost",
        )
        return True

    def relay_events(self) -> bool:
        events = self._queue.claim_events(self._worker_id, EVENT_BATCH, EVENT_LEASE_SECONDS)
        for event in events:
            handler = self._handlers.get(event.event_type)
            error: str | None = None
            if handler is not None:
                try:
                    handler(event)
                except Exception as failure:
                    logger.exception("outbox.delivery_failed", event_id=str(event.id))
                    error = f"{type(failure).__name__}: {failure}"[:1000]
            self._queue.complete_event(event.id, self._worker_id, error)
        return bool(events)

    def run(self, *, drain: bool = False) -> None:
        logger.info("worker.started", worker_id=self._worker_id, version=__version__)
        while not self._stopping.is_set():
            busy = self.run_once()
            if not busy:
                if drain:
                    break
                self._stopping.wait(self._poll_seconds)
        logger.info("worker.stopped", worker_id=self._worker_id)


def graph_handlers(
    index: EventHandler, projector: GraphProjector, communities: GraphRagIndexer | None = None
) -> dict[str, EventHandler]:
    """The events each projection subscribes to.

    The community index follows the graph: a change to the graph marks it stale, after the
    graph itself has been updated, and a requested build runs here.
    """
    stale: tuple[EventHandler, ...] = (communities.handle_graph_changed,) if communities else ()
    handlers: dict[str, EventHandler] = {
        INGESTED_EVENT: fan_out(index, projector.handle_ingested, *stale),
        **dict.fromkeys(ENTITY_EVENTS, fan_out(projector.handle_entity_changed, *stale)),
        REVIEWED_EVENT: fan_out(projector.handle_relationship_reviewed, *stale),
    }
    if communities is not None:
        handlers[BUILD_REQUESTED] = communities.handle_build_requested
    return handlers


def fan_out(*handlers: EventHandler) -> EventHandler:
    """Deliver one event to several projections.

    Every handler runs even when an earlier one fails, and the event is delivered again if any
    failed; the handlers are idempotent, so the ones that succeeded do nothing the second time.
    """

    def deliver(event: OutboxMessage) -> None:
        failures: list[Exception] = []
        for handler in handlers:
            try:
                handler(event)
            except Exception as failure:
                logger.exception("outbox.handler_failed", event_id=str(event.id))
                failures.append(failure)
        if failures:
            raise failures[0]

    return deliver


def default_worker_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def build_worker(settings: Settings, database: Database) -> Worker:
    units_of_work = PostgresUnitOfWorkFactory(database.engine)
    stores = blob_store_factory(settings)
    # The model of each task is chosen per workspace when its work starts (ADR-027).
    models = model_stack(settings, units_of_work).models
    stack = retrieval_stack(settings, units_of_work, stores, models=models)
    graph = graph_stack(units_of_work, stores)
    communities = graphrag_stack(settings, units_of_work, models=models)
    return Worker(
        PostgresWorkQueue(database.engine),
        ingestion_pipeline(settings, units_of_work, models=models),
        worker_id=default_worker_id(),
        lease_seconds=settings.worker_lease_seconds,
        poll_seconds=settings.worker_poll_seconds,
        # The search index, the knowledge graph and the community index follow the canonical
        # records through the outbox (ADR-018).
        handlers=graph_handlers(
            stack.indexing.handle_ingested, graph.projector, communities.indexer
        ),
    )


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker", description=__doc__.splitlines()[0]
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="one pass, then exit")
    mode.add_argument("--drain", action="store_true", help="run until no work is left")
    arguments = parser.parse_args(argv)

    settings = get_settings()
    configure_logging(settings)
    database = Database(settings.database_url, pool_size=2)
    worker = build_worker(settings, database)

    def _stop(signum: int, _: FrameType | None) -> None:
        logger.info("worker.stopping", signal=signum)
        worker.stop()

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)
    try:
        if arguments.once:
            worker.run_once()
        else:
            worker.run(drain=arguments.drain)
    finally:
        database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
