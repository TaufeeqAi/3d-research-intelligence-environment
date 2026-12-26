"""Connects the metrics of this deployment to what they measure.

Part of the composition root: the API and the worker call one function each when they start, and
the command line one when a command has found something worth watching.
Everything that is read at export time is read here, so that a broken reading leaves its own
metric without a value and nothing else.

The API reports what the whole deployment shares: the queues, the database server, the state of
each dependency and the last backup. It keeps answering when a worker has died, which is when
the queues matter most. With several API processes each reports the same numbers, so queries
take the maximum and never the sum.
"""

from collections.abc import Callable, Iterable, Mapping, Sequence
from pathlib import Path
from typing import Any

from fastapi import FastAPI
from sqlalchemy import Engine
from sqlalchemy.pool import QueuePool

from app.api.telemetry import route_templates
from app.application.evaluation.retrieval import SUITE as RETRIEVAL_SUITE
from app.application.graph.projection import ENTITY_EVENTS, REVIEWED_EVENT
from app.application.retrieval.indexing import INGESTED_EVENT
from app.application.system.readiness import DependencyProbe
from app.core import metrics
from app.core.config import Settings
from app.core.metrics import (
    UNMATCHED_ROUTE,
    Background,
    Reading,
    ReadingOverdueError,
    recorder,
)
from app.core.telemetry import export_metrics_once
from app.domain.graphrag.models import BUILD_REQUESTED
from app.domain.ingestion.models import TERMINAL_STATES
from app.domain.vocabulary import IngestionState
from app.infrastructure.llm.anthropic_chat import PRICES
from app.infrastructure.observability.backup import BackupStatus, read_backup_status
from app.infrastructure.postgres.monitoring import PostgresMonitor, QueueCount, ServerNumbers

# The events a projection subscribes to (app.worker.graph_handlers). Others have nobody to
# deliver to and are counted together.
PROJECTED_EVENTS = frozenset({INGESTED_EVENT, *ENTITY_EVENTS, REVIEWED_EVENT, BUILD_REQUESTED})

# As the metrics name them: everything nobody subscribes to is "other".
REPORTED_EVENTS = (*sorted(PROJECTED_EVENTS), metrics.OTHER)

UNFINISHED_JOBS = tuple(state.value for state in IngestionState if state not in TERMINAL_STATES)


def declare_labels(settings: Settings) -> None:
    """The label values both processes know once they have their settings.

    Administrators type model names in the settings page; only the names the deployment itself
    is configured with, and those with a known price, are told apart in metrics.
    """
    configured = (
        settings.extraction_model,
        settings.verification_model,
        settings.synthesis_model,
        settings.counterevidence_model,
        settings.graphrag_report_model,
        settings.embedding_model,
    )
    recorder.allow(metrics.MODEL, {*PRICES, *(name for name in configured if name)})
    recorder.allow(metrics.EVENT_TYPE, PROJECTED_EVENTS)


# ------------------------------------------------------------------------------------ readers
def _value(read: Callable[[], float]) -> metrics.Reader:
    return lambda: [Reading(read())]


def watch_pool(engine: Engine) -> None:
    pool = engine.pool
    if not isinstance(pool, QueuePool):
        return
    # SQLAlchemy opens at most the pool's size and its overflow, and hides the latter.
    limit = pool.size() + getattr(pool, "_max_overflow", 0)
    recorder.watch(
        metrics.POOL_CONNECTIONS,
        lambda: [
            Reading(pool.checkedout(), {"state": "in_use"}),
            Reading(pool.checkedin(), {"state": "idle"}),
        ],
    )
    recorder.watch(metrics.POOL_LIMIT, _value(lambda: limit))


def _oldest(counts: Sequence[QueueCount]) -> float:
    return max((c.oldest_seconds for c in counts if c.oldest_seconds is not None), default=0.0)


def watch_queues(monitor: PostgresMonitor) -> None:
    read = Background(monitor.queues)

    def of(queue: str) -> list[QueueCount]:
        counts: list[QueueCount] = read()
        return [count for count in counts if count.queue == queue]

    # An empty queue is reported as zero: a line that ends says that nobody is counting, and the
    # collector repeats its last value for a while, which keeps an alert alive.
    def jobs() -> Iterable[Reading]:
        waiting = dict.fromkeys(UNFINISHED_JOBS, 0)
        waiting |= {count.label: count.waiting for count in of("ingestion_jobs")}
        return [Reading(number, {"state": state}) for state, number in waiting.items()]

    def events() -> Iterable[Reading]:
        for event_type in REPORTED_EVENTS:
            for state in ("waiting", "failing", "given_up"):
                yield Reading(0, {"event_type": event_type, "state": state})
        for count in of("outbox_events"):
            event = {"event_type": count.label}
            yield Reading(count.waiting - count.failing, {**event, "state": "waiting"})
            yield Reading(count.failing, {**event, "state": "failing"})
        for count in of("outbox_events_given_up"):
            yield Reading(count.waiting, {"event_type": count.label, "state": "given_up"})

    recorder.watch(metrics.JOBS, jobs)
    recorder.watch(metrics.JOB_WAIT, _value(lambda: _oldest(of("ingestion_jobs"))))
    recorder.watch(metrics.EVENTS, events)

    def ages() -> Iterable[Reading]:
        # Events nobody subscribes to share a label; their ages must not be added up.
        by_type: dict[str, float] = dict.fromkeys(REPORTED_EVENTS, 0.0)
        for count in of("outbox_events"):
            label = count.label if count.label in PROJECTED_EVENTS else metrics.OTHER
            by_type[label] = max(by_type.get(label, 0.0), count.oldest_seconds or 0.0)
        return [Reading(age, {"event_type": label}) for label, age in by_type.items()]

    recorder.watch(metrics.EVENT_AGE, ages)


def watch_server(monitor: PostgresMonitor) -> None:
    read = Background(monitor.server)

    def number(pick: Callable[[ServerNumbers], float]) -> metrics.Reader:
        return _value(lambda: pick(read()))

    recorder.watch(metrics.DATABASE_CONNECTIONS, number(lambda n: n.connections))
    recorder.watch(metrics.DATABASE_CONNECTION_LIMIT, number(lambda n: n.connection_limit))
    # Adding up the files takes seconds on a slow disk, and the sum changes slowly.
    recorder.watch(metrics.DATABASE_BYTES, _value(Background(monitor.size_bytes, every=600)))
    recorder.watch(metrics.DATABASE_DEADLOCKS, number(lambda n: n.deadlocks))
    recorder.watch(metrics.DATABASE_ROLLBACKS, number(lambda n: n.rollbacks))


def watch_dependencies(probes: Sequence[DependencyProbe]) -> None:
    asked = {probe.name: Background(probe.check) for probe in probes}

    def read() -> Iterable[Reading]:
        for name, answers in asked.items():
            try:
                ready = answers() is True
            except ReadingOverdueError:  # it hangs, which is no better than refusing
                ready = False
            yield Reading(float(ready), {"dependency": name})

    recorder.watch(metrics.DEPENDENCY_READY, read)


def watch_backup(status_file: Path) -> None:
    def read() -> BackupStatus | None:
        return read_backup_status(status_file)

    def readable() -> Iterable[Reading]:
        return [Reading(float(read() is not None))]

    def finished() -> Iterable[Reading]:
        status = read()
        return [] if status is None else [Reading(status.last_success_at.timestamp())]

    def verified() -> Iterable[Reading]:
        status = read()
        return [] if status is None else [Reading(float(status.verified))]

    recorder.watch(metrics.BACKUP_READABLE, readable)
    recorder.watch(metrics.BACKUP_TIME, finished)
    recorder.watch(metrics.BACKUP_VERIFIED, verified)


# ---------------------------------------------------------------------------------- processes
def watch_api(
    settings: Settings, app: FastAPI, engine: Engine, probes: Sequence[DependencyProbe]
) -> None:
    declare_labels(settings)
    recorder.allow(metrics.ROUTE, {*route_templates(app).values(), UNMATCHED_ROUTE})
    monitor = PostgresMonitor(settings.database_url)
    watch_pool(engine)
    watch_queues(monitor)
    watch_server(monitor)
    watch_dependencies(probes)
    if settings.backup_status_file:
        watch_backup(Path(settings.backup_status_file))


def watch_worker(
    settings: Settings,
    engine: Engine,
    *,
    heartbeat: Callable[[], float],
    busy_seconds: Callable[[], float],
) -> None:
    declare_labels(settings)
    watch_pool(engine)
    recorder.watch(metrics.WORKER_HEARTBEAT, _value(heartbeat))
    recorder.watch(metrics.WORKER_BUSY, _value(busy_seconds))


# -------------------------------------------------------------------------------- commands
def _mean(measured: object) -> float | None:
    """The mean of an evaluated measure, whichever of the suites wrote it down."""
    if not isinstance(measured, Mapping):
        return None
    estimate = measured.get("estimate", measured)
    mean = estimate.get("mean") if isinstance(estimate, Mapping) else None
    return float(mean) if isinstance(mean, (int, float)) else None


def _scores(suite: str, configuration: str, measured: Mapping[str, object]) -> list[Reading]:
    return [
        Reading(mean, {"suite": suite, "configuration": configuration, "measure": measure})
        for measure, value in measured.items()
        if (mean := _mean(value)) is not None
    ]


def report_command(settings: Settings, command: str, result: Mapping[str, Any]) -> None:
    """Send what a command found out about the quality of the data to the collector.

    The graph check and the evaluations run now and then, by hand or on a schedule, and end. An
    alert on what they found needs it as a metric. Other commands have nothing to report.
    """
    if command == "check-graph":
        problems = len(result["problems"])
        recorder.watch(metrics.GRAPH_PROBLEMS, lambda: [Reading(problems)])
    elif command == "evaluate-retrieval":
        scores = [
            reading
            for name, measured in result["metrics"].items()
            for reading in _scores(RETRIEVAL_SUITE, name, measured)
        ]
        recorder.watch(metrics.EVALUATION_SCORE, lambda: scores)
    elif command in ("evaluate-conflicts", "evaluate-hypotheses"):
        measured = _scores(result["suite"], metrics.NONE, result["metrics"])
        recorder.watch(metrics.EVALUATION_SCORE, lambda: measured)
    else:
        return
    export_metrics_once(settings)
