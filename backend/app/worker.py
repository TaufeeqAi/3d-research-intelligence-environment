"""The ingestion worker: runs ingestion jobs and relays outbox events.

    uv run python -m app.worker            # run until stopped (Ctrl+C or SIGTERM)
    uv run python -m app.worker --drain    # run until no work is left, then exit
    uv run python -m app.worker --once     # one pass: at most one job and one event batch

It also carries out deletions and prepares exports (ADR-031).

Several workers can run side by side; leases in the database keep them from taking the same
job or event, and an expired lease lets another worker continue the work.

A dependency that is down does not stop the worker: it waits and goes on when the dependency is
back. Asked to stop, it finishes the stage it is in, hands the rest back and exits
(docs/operations/failure-modes.md).
"""

import argparse
import signal
import threading
import time
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import contextmanager
from types import FrameType
from uuid import UUID

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode

from app import __version__
from app.application.graph.projection import ENTITY_EVENTS, REVIEWED_EVENT, GraphProjector
from app.application.graphrag.indexer import GraphRagIndexer
from app.application.ingestion.pipeline import IngestionPipeline
from app.application.lifecycle.export import remove_unfinished
from app.application.lifecycle.work import LifecycleWorker
from app.application.observation import TRACEPARENT
from app.application.ports import OutboxMessage, WorkQueue
from app.application.retrieval.indexing import INGESTED_EVENT
from app.composition import (
    blob_store_factory,
    document_parser,
    graph_stack,
    graphrag_stack,
    ingestion_pipeline,
    lifecycle_stack,
    model_stack,
    retrieval_stack,
)
from app.core import metrics
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.metrics import recorder
from app.core.otlp import process_id
from app.core.redaction import describe_exception
from app.core.telemetry import (
    configure_metrics,
    configure_tracing,
    flush_telemetry,
    instrument_engine,
    remote_context,
)
from app.domain.common.errors import UnavailableError
from app.domain.graphrag.models import BUILD_REQUESTED
from app.infrastructure.parsing.confinement import KERNEL_LAYERS
from app.infrastructure.parsing.sandbox import ParserIsolationError, remove_leftovers
from app.infrastructure.postgres.database import Database, bypasses_row_security
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.monitoring import watch_worker

logger = get_logger("app.worker")
tracer = trace.get_tracer("app.worker")

type EventHandler = Callable[[OutboxMessage], None]

SERVICE_NAME = "research-ingestion-worker"
EVENT_BATCH = 50
EVENT_LEASE_SECONDS = 60
# Deliveries that fail for a reason other than an outage back off from 30 seconds to an hour;
# after this many the event is given up, about an hour after the first one.
MAX_EVENT_ATTEMPTS = 8
# A job is not held longer than this without a break, however often its lease was renewed.
MAX_HOLD_SECONDS = 2 * 60 * 60
# The longest pause between two passes while the database cannot be used.
MAX_PAUSE_SECONDS = 30.0


class Activity:
    """What the worker is doing, read by the exporter of metrics from another thread."""

    def __init__(
        self,
        clock: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,
    ) -> None:
        self._clock = clock
        self._wall_clock = wall_clock
        self._busy = 0.0
        self._since: float | None = None
        self._heartbeat = wall_clock()

    @contextmanager
    def work(self) -> Iterator[None]:
        """A piece of work: time spent in it is busy time, and both its ends are progress."""
        self._since = self._clock()
        self.progress()
        try:
            yield
        finally:
            self._busy = self.busy_seconds()
            self._since = None
            self.progress()

    def progress(self) -> None:
        self._heartbeat = self._wall_clock()

    def heartbeat(self) -> float:
        return self._heartbeat

    def busy_seconds(self) -> float:
        since = self._since
        return self._busy + (self._clock() - since if since is not None else 0.0)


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
        lifecycle: LifecycleWorker | None = None,
        max_event_attempts: int = MAX_EVENT_ATTEMPTS,
    ) -> None:
        self._queue = queue
        self._pipeline = pipeline
        self._worker_id = worker_id
        self._lease_seconds = lease_seconds
        self._renew_seconds = lease_seconds / 3
        self._poll_seconds = poll_seconds
        # Projections subscribe here: the search index and the knowledge graph. An event
        # without a handler has nobody to deliver to and is marked processed.
        self._handlers = dict(handlers or {})
        # Deletions and exports (ADR-031).
        self._lifecycle = lifecycle
        self._max_event_attempts = max_event_attempts
        self._stopping = threading.Event()
        self.activity = Activity()

    @property
    def worker_id(self) -> str:
        return self._worker_id

    def stop(self) -> None:
        self._stopping.set()

    def run_once(self) -> bool:
        """One pass over the queues. True if anything was done."""
        did_events = self.relay_events()
        did_job = self.run_job()
        # Asked to stop meanwhile, it begins nothing new: an export can take many minutes.
        did_lifecycle = (
            self._lifecycle is not None
            and not self._stopping.is_set()
            and self._lifecycle.run_one(self._worker_id)
        )
        self.activity.progress()
        return did_events or did_job or did_lifecycle

    def run_job(self) -> bool:
        claimed = self._queue.claim_job(self._worker_id, self._lease_seconds)
        if claimed is None:
            return False
        logger.info("ingestion.job_claimed", job_id=str(claimed.job_id))
        with self.activity.work(), self._lease_renewed(claimed.job_id):
            job = self._pipeline.process(claimed, self._worker_id, self._stopping.is_set)
        logger.info(
            "ingestion.job_released",
            job_id=str(claimed.job_id),
            state=job.state.value if job else "lost",
        )
        return True

    @contextmanager
    def _lease_renewed(self, job_id: UUID) -> Iterator[None]:
        """Renew the job's lease while its stages run.

        A stage can outlast the lease (a model provider that answers slowly), and another worker
        would then start the same work. The renewal ends when the job does, or after
        ``MAX_HOLD_SECONDS``, so a worker that hangs for good does not keep a job for ever.
        """
        finished = threading.Event()

        def renew() -> None:
            for _ in range(int(MAX_HOLD_SECONDS / self._renew_seconds)):
                if finished.wait(self._renew_seconds):
                    return
                try:
                    if not self._queue.extend_lease(job_id, self._worker_id, self._lease_seconds):
                        return  # handed back, or taken over; the next save finds out
                except UnavailableError:
                    continue  # the lease has two more renewals to spare
            logger.warning("ingestion.lease_no_longer_renewed", job_id=str(job_id))

        thread = threading.Thread(target=renew, name="lease-renewal", daemon=True)
        thread.start()
        try:
            yield
        finally:
            finished.set()
            # Not without end: a renewal can hang on a database that does not answer.
            thread.join(timeout=5)

    def relay_events(self) -> bool:
        events = self._queue.claim_events(self._worker_id, EVENT_BATCH, EVENT_LEASE_SECONDS)
        for event in events:
            if self._stopping.is_set() or not self._deliver(event):
                # Stopping, or a dependency is down and the rest would fail the same way: hand
                # back what is left instead of holding it until the lease expires.
                self._queue.release(self._worker_id)
                break
        return bool(events)

    def _deliver(self, event: OutboxMessage) -> bool:
        """Deliver one event and record the outcome. False when a dependency is down."""
        handler = self._handlers.get(event.event_type)
        if handler is None:
            recorder.observe(
                metrics.DELIVERY_SECONDS, 0, event_type=event.event_type, outcome="ignored"
            )
            self._queue.complete_event(event.id, self._worker_id, None)
            return True
        with self.activity.work():
            failure = self._hand_over(event, handler)
        if failure is None:
            self._queue.complete_event(event.id, self._worker_id, None)
            return True
        transient = isinstance(failure, UnavailableError)
        given_up = self._queue.fail_event(
            event.id,
            self._worker_id,
            # Without any content: the text is stored where operators read it across tenants.
            describe_exception(failure),
            transient=transient,
            max_attempts=self._max_event_attempts,
        )
        if given_up:
            logger.error(
                "outbox.event_given_up", event_id=str(event.id), event_type=event.event_type
            )
        return not transient

    def _hand_over(self, event: OutboxMessage, handler: EventHandler) -> Exception | None:
        """Call the projections and report how it went. Returns what went wrong."""
        started = time.perf_counter()
        problem: Exception | None = None
        # The delivery continues the trace of the change that wrote the event.
        with tracer.start_as_current_span(
            "outbox.deliver",
            context=remote_context(event.payload.get(TRACEPARENT)),
            kind=SpanKind.CONSUMER,
            attributes={
                "research.event_type": event.event_type,
                "research.event_id": str(event.id),
                "research.tenant_id": str(event.tenant_id),
                "research.attempt": event.attempts + 1,
            },
        ) as span:
            try:
                handler(event)
            except Exception as failure:
                problem = failure
                span.add_event("exception", {"exception.type": type(failure).__qualname__})
                span.set_status(Status(StatusCode.ERROR))
                logger.exception(
                    "outbox.delivery_failed",
                    event_id=str(event.id),
                    event_type=event.event_type,
                    attempt=event.attempts + 1,
                    transient=isinstance(failure, UnavailableError),
                )
            outcome = "delivered" if problem is None else "failed"
            span.set_attribute("research.outcome", outcome)
            recorder.observe(
                metrics.DELIVERY_SECONDS,
                time.perf_counter() - started,
                event_type=event.event_type,
                outcome=outcome,
            )
        return problem

    def run(self, *, drain: bool = False) -> None:
        """Work until stopped, or with ``drain`` until nothing is left.

        A pass that fails (the database went away) is logged and tried again after a pause that
        grows to ``MAX_PAUSE_SECONDS``: a worker that exits during an outage would need somebody
        to start it again. A draining worker has a caller to report to, so it raises instead.
        """
        logger.info("worker.started", worker_id=self._worker_id, version=__version__)
        failures = 0
        # Leases under this worker's own name are left over: from a run that was killed (a
        # restarted container keeps its name), or later from a pass that a database outage ended.
        holds_leftovers = killed_before = True
        while not self._stopping.is_set():
            try:
                if holds_leftovers:
                    released = self._queue.release(self._worker_id, interrupted=killed_before)
                    holds_leftovers = killed_before = False
                    if released:
                        logger.info("worker.leases_released", count=released)
                busy = self.run_once()
            except Exception:
                if drain:
                    raise
                failures += 1
                holds_leftovers = True
                pause = min(self._poll_seconds * 2 ** min(failures, 10), MAX_PAUSE_SECONDS)
                logger.exception("worker.pass_failed", failures=failures, retry_in_seconds=pause)
                self._stopping.wait(pause)
                continue
            if failures:
                logger.info("worker.recovered", failures=failures)
                failures = 0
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
    return process_id()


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
        lifecycle=lifecycle_stack(settings, units_of_work, database.engine, stack.index).worker,
    )


def _named(settings: Settings) -> Settings:
    """On one machine the worker reads the same .env as the API, name included. Its telemetry
    must not appear as the API's."""
    if settings.service_name != Settings.model_fields["service_name"].default:
        return settings
    return settings.model_copy(update={"service_name": SERVICE_NAME})


def prepare_parser(settings: Settings) -> bool:
    """Try the parser's isolation before the first paper arrives. False when this machine does
    not give what the settings require: every job would fail, so the worker does not start."""
    remove_leftovers()
    try:
        layers = document_parser(settings).isolation()
    except ParserIsolationError:
        logger.exception("worker.parser_not_isolated")
        return False
    if layers >= KERNEL_LAYERS:
        logger.info("worker.parser_isolated", keys=sorted(layers))
    else:
        logger.warning("worker.parser_isolated_without_the_kernel", keys=sorted(layers))
    return True


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="python -m app.worker", description=__doc__.splitlines()[0]
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--once", action="store_true", help="one pass, then exit")
    mode.add_argument("--drain", action="store_true", help="run until no work is left")
    arguments = parser.parse_args(argv)

    settings = _named(get_settings())
    configure_logging(settings)
    tracer_provider = configure_tracing(settings)
    database = Database(settings.database_url, pool_size=2)
    if bypasses_row_security(database.engine):
        logger.error("worker.database_role_bypasses_row_level_security")
        database.dispose()
        return 1
    remove_unfinished(settings.export_scratch_path)
    if not prepare_parser(settings):
        database.dispose()
        return 1
    instrument_engine(database.engine, tracer_provider)
    worker = build_worker(settings, database)
    watch_worker(
        settings,
        database.engine,
        heartbeat=worker.activity.heartbeat,
        busy_seconds=worker.activity.busy_seconds,
    )
    configure_metrics(settings)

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
        flush_telemetry()
        database.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
