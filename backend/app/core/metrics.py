"""The metrics of this application: one catalogue, and the recorder that writes to it.

Every metric is declared in :data:`CATALOGUE` with its labels and the values each label may
take. Labels are closed sets (ADR-015): a value that is not in the set is recorded as
``other``, so a paper, a user, a question, a URL or a model name somebody typed can neither
appear in a metric nor multiply its series. Dashboards and alert rules are tested against the
catalogue, so a renamed metric fails a test instead of leaving an empty panel.

Metrics are exported by OTLP to the collector and nowhere else: the API has no scrape endpoint.
Names are the Prometheus names, units included; the collector is told not to rewrite them.

Nothing is recorded until :func:`Recorder.install` is given a meter provider, so tests, tools
and deployments without a collector pay nothing.
"""

import threading
import time
from collections.abc import Callable, Iterable, Iterator, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from opentelemetry.metrics import CallbackOptions, Counter, Histogram, MeterProvider, Observation

from app.core.logging import get_logger
from app.core.redaction import describe_exception
from app.domain.ai.models import ModelTask, ProviderId
from app.domain.evaluation import conflict_metrics, hypothesis_metrics, retrieval_metrics
from app.domain.research.models import AnswerStatus
from app.domain.research.routing import RetrievalPath
from app.domain.vocabulary import FailureClass, IndexBuildStatus, IngestionState

logger = get_logger(__name__)

OTHER = "other"
NONE = "none"


class Kind(StrEnum):
    COUNTER = "counter"
    HISTOGRAM = "histogram"
    # Read when metrics are exported, from a function registered with ``Recorder.watch``.
    GAUGE = "gauge"
    WATCHED_COUNTER = "watched_counter"


@dataclass(frozen=True, slots=True)
class Label:
    name: str
    # None: the values are known only once the process is wired up (its routes, its models) and
    # are declared then with ``Recorder.allow``.
    values: frozenset[str] | None


@dataclass(frozen=True, slots=True)
class Metric:
    name: str
    kind: Kind
    description: str
    labels: tuple[Label, ...] = ()
    buckets: tuple[float, ...] | None = None


@dataclass(frozen=True, slots=True)
class Reading:
    """One value of a watched metric."""

    value: float
    labels: Mapping[str, str] | None = None


type Reader = Callable[[], Iterable[Reading]]


def _label(name: str, *values: str) -> Label:
    return Label(name, frozenset({*values, OTHER}))


def _enum(name: str, members: Iterable[StrEnum], *more: str) -> Label:
    return _label(name, *(member.value for member in members), *more)


# ---------------------------------------------------------------------------------- labels
METHOD = _label("method", "GET", "POST", "PUT", "PATCH", "DELETE", "HEAD", "OPTIONS")
ROUTE = Label("route", None)
STATUS_CLASS = _label("status_class", "1xx", "2xx", "3xx", "4xx", "5xx")
# Why the API refused a request before doing its work. See ``count_refused``.
REFUSAL = _label(
    "reason", "rate_limit", "concurrency_limit", "body_too_large", "timeout", "origin", "host",
    "headers_too_large",
)  # fmt: skip
FAILURE_CLASS = _enum("failure_class", FailureClass, NONE)
STAGE = _enum("stage", IngestionState)
STATE = _enum("state", IngestionState)
STAGE_OUTCOME = _label(
    "outcome", "completed", "failed", "waiting", "needs_review", "lost"
)  # fmt: skip
JOB_OUTCOME = _label("outcome", "completed", "failed", "needs_review")
EVENT_TYPE = Label("event_type", None)
DELIVERY_OUTCOME = _label("outcome", "delivered", "failed", "ignored")
EVENT_STATE = _label("state", "waiting", "failing", "given_up")
PATH = _enum("path", RetrievalPath)
RETRIEVAL_OUTCOME = _label("outcome", "found", "empty", "failed", "refused")
ANSWER_OUTCOME = _enum("outcome", AnswerStatus, "failed", "refused")
ANSWER_STEP = _label("step", "retrieve", "draft", "check", "counterevidence")
ANSWER_STEP_OUTCOME = _label("outcome", "completed", "failed", "refused")
BUILD_OUTCOME = _enum("outcome", IndexBuildStatus)
PROVIDER = _enum("provider", ProviderId, "embedding_service")
MODEL = Label("model", None)
TASK = _enum("task", ModelTask, "embedding")
CALL_OUTCOME = _label(
    "outcome", "ok", "budget_exceeded", "timeout", "provider_error", "malformed", "declined"
)  # fmt: skip
DIRECTION = _label("direction", "input", "output")
CONNECTION_STATE = _label("state", "in_use", "idle")
DEPENDENCY = _label("dependency", "database", "search_index", "object_storage", "limit_store")
BOUNDARY = _label("boundary", "row_level_security", "object_storage")
SUITE = _label("suite", "retrieval-baselines", "conflict-detection", "hypothesis-structure")
MEASURE = _label(
    "measure",
    *retrieval_metrics.METRICS,
    *conflict_metrics.METRICS,
    *hypothesis_metrics.GATING,
)
CONFIGURATION = _label("configuration", *"ABCDEFR", NONE)

_REQUEST_SECONDS = (0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 0.75, 1, 1.5, 2, 5, 10, 30)
_WORK_SECONDS = (0.05, 0.25, 1, 2.5, 5, 10, 30, 60, 120, 300, 600, 1800)
_JOB_SECONDS = (5, 15, 30, 60, 120, 300, 600, 1200, 1800, 3600, 7200, 21600)
_MODEL_SECONDS = (0.25, 0.5, 1, 2, 5, 10, 20, 40, 60, 120, 300, 600)

# ------------------------------------------------------------------------------- catalogue
HTTP_SECONDS = Metric(
    "research_http_request_duration_seconds",
    Kind.HISTOGRAM,
    "Time from receiving a request to sending the status line of its response. A streamed "
    "answer is acknowledged then; its whole duration is an answer metric.",
    (METHOD, ROUTE, STATUS_CLASS),
    _REQUEST_SECONDS,
)
HTTP_REFUSED = Metric(
    "research_http_requests_refused_total",
    Kind.COUNTER,
    "Requests refused before any work was done, by the limit that refused them.",
    (REFUSAL,),
)
STAGE_SECONDS = Metric(
    "research_ingestion_stage_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one run of an ingestion stage. 'waiting' is a stage that will be asked again.",
    (STAGE, STAGE_OUTCOME, FAILURE_CLASS),
    _WORK_SECONDS,
)
JOB_SECONDS = Metric(
    "research_ingestion_job_duration_seconds",
    Kind.HISTOGRAM,
    "Time from the upload to the end of an ingestion job, waiting and retries included.",
    (JOB_OUTCOME, FAILURE_CLASS),
    _JOB_SECONDS,
)
JOBS = Metric(
    "research_ingestion_jobs",
    Kind.GAUGE,
    "Unfinished ingestion jobs of all tenants, by state.",
    (STATE,),
)
JOB_WAIT = Metric(
    "research_ingestion_oldest_ready_job_seconds",
    Kind.GAUGE,
    "How long the longest-waiting job that a worker could take has been waiting.",
)
EVENTS = Metric(
    "research_outbox_events",
    Kind.GAUGE,
    "Undelivered outbox events of all tenants. 'failing' ones have failed at least once and are "
    "tried again; 'given_up' ones are not, until an operator queues them again.",
    (EVENT_TYPE, EVENT_STATE),
)
EVENT_AGE = Metric(
    "research_outbox_oldest_event_seconds",
    Kind.GAUGE,
    "Age of the oldest undelivered outbox event: how far projections are behind.",
    (EVENT_TYPE,),
)
DELIVERY_SECONDS = Metric(
    "research_outbox_delivery_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one delivery of an outbox event to its projections.",
    (EVENT_TYPE, DELIVERY_OUTCOME),
    _WORK_SECONDS,
)
RETRIEVAL_SECONDS = Metric(
    "research_retrieval_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one retrieval, all paths and fusion included, without answer drafting.",
    (RETRIEVAL_OUTCOME,),
    _REQUEST_SECONDS,
)
RETRIEVAL_PATH_SECONDS = Metric(
    "research_retrieval_path_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one path of a retrieval, and whether it found anything.",
    (PATH, RETRIEVAL_OUTCOME),
    _REQUEST_SECONDS,
)
ANSWER_SECONDS = Metric(
    "research_answer_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of answering one question, from the request to the stored run.",
    (ANSWER_OUTCOME, FAILURE_CLASS),
    _MODEL_SECONDS,
)
ANSWER_STEP_SECONDS = Metric(
    "research_answer_step_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one step of answering a question.",
    (ANSWER_STEP, ANSWER_STEP_OUTCOME),
    _MODEL_SECONDS,
)
FIRST_EVENT_SECONDS = Metric(
    "research_answer_first_event_seconds",
    Kind.HISTOGRAM,
    "Time from receiving a streamed question to sending its first event.",
    (),
    _REQUEST_SECONDS,
)
BUILD_SECONDS = Metric(
    "research_community_index_build_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one build of the GraphRAG community index.",
    (BUILD_OUTCOME, FAILURE_CLASS),
    _WORK_SECONDS,
)
MODEL_SECONDS = Metric(
    "research_llm_request_duration_seconds",
    Kind.HISTOGRAM,
    "Duration of one model call, the client's own retries included.",
    (PROVIDER, MODEL, TASK, CALL_OUTCOME),
    _MODEL_SECONDS,
)
MODEL_TOKENS = Metric(
    "research_llm_tokens_total",
    Kind.COUNTER,
    "Tokens the provider reported for model calls.",
    (PROVIDER, MODEL, TASK, DIRECTION),
)
MODEL_COST = Metric(
    "research_llm_cost_usd_total",
    Kind.COUNTER,
    "Estimated cost of model calls whose price is known.",
    (PROVIDER, MODEL, TASK),
)
MODEL_RETRIES = Metric(
    "research_llm_retries_total",
    Kind.COUNTER,
    "Requests to a model provider that the client had to send again.",
    (PROVIDER, TASK),
)
POOL_CONNECTIONS = Metric(
    "research_db_pool_connections",
    Kind.GAUGE,
    "Database connections held by this process.",
    (CONNECTION_STATE,),
)
POOL_LIMIT = Metric(
    "research_db_pool_limit",
    Kind.GAUGE,
    "The most database connections this process will open.",
)
DATABASE_CONNECTIONS = Metric(
    "research_database_connections",
    Kind.GAUGE,
    "Client connections open on the database server, from every client.",
)
DATABASE_CONNECTION_LIMIT = Metric(
    "research_database_connection_limit",
    Kind.GAUGE,
    "The most connections the database server accepts.",
)
DATABASE_BYTES = Metric(
    "research_database_size_bytes",
    Kind.GAUGE,
    "Size of the canonical database on disk.",
)
DATABASE_DEADLOCKS = Metric(
    "research_database_deadlocks_total",
    Kind.WATCHED_COUNTER,
    "Deadlocks the database server has detected in the canonical database.",
)
DATABASE_ROLLBACKS = Metric(
    "research_database_rollbacks_total",
    Kind.WATCHED_COUNTER,
    "Transactions rolled back in the canonical database.",
)
DEPENDENCY_READY = Metric(
    "research_dependency_ready",
    Kind.GAUGE,
    "1 when the dependency answers the API's readiness probe, otherwise 0.",
    (DEPENDENCY,),
)
WORKER_HEARTBEAT = Metric(
    "research_worker_heartbeat_timestamp_seconds",
    Kind.GAUGE,
    "When the worker last made progress: finished a pass over the queues, or started or "
    "finished a piece of work (Unix time).",
)
WORKER_BUSY = Metric(
    "research_worker_busy_seconds_total",
    Kind.WATCHED_COUNTER,
    "Time the worker has spent working rather than waiting for work.",
)
BOUNDARY_VIOLATIONS = Metric(
    "research_tenant_boundary_violations_total",
    Kind.COUNTER,
    "Attempts by the backend itself to cross a tenant boundary that the second line of "
    "defence refused. Any value above zero is a defect.",
    (BOUNDARY,),
)
GRAPH_PROBLEMS = Metric(
    "research_graph_check_problems",
    Kind.GAUGE,
    "Relationships without resolvable provenance found by the last graph check.",
)
EVALUATION_SCORE = Metric(
    "research_evaluation_score",
    Kind.GAUGE,
    "Mean score of the last evaluation run of a suite.",
    (SUITE, CONFIGURATION, MEASURE),
)
BACKUP_TIME = Metric(
    "research_backup_last_success_timestamp_seconds",
    Kind.GAUGE,
    "When the last complete backup finished (Unix time), read from the backup status file.",
)
BACKUP_VERIFIED = Metric(
    "research_backup_verified",
    Kind.GAUGE,
    "1 when the last complete backup was verified, otherwise 0.",
)
BACKUP_READABLE = Metric(
    "research_backup_status_readable",
    Kind.GAUGE,
    "1 when the configured backup status file could be read and understood, otherwise 0.",
)

CATALOGUE: Mapping[str, Metric] = {
    metric.name: metric for metric in list(globals().values()) if isinstance(metric, Metric)
}

# Values the API declares for its routes when no route matched the request.
UNMATCHED_ROUTE = "unmatched"


class Recorder:
    """Writes metrics to the installed meter provider, holding every label to its values."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._allowed: dict[str, frozenset[str]] = {}
        self._readers: dict[str, Reader] = {}
        self._failing: set[str] = set()
        self._counters: dict[str, Counter] = {}
        self._histograms: dict[str, Histogram] = {}

    # ----------------------------------------------------------------------- set-up
    def install(self, provider: MeterProvider) -> None:
        """Send everything recorded from now on to ``provider``."""
        meter = provider.get_meter("app")
        counters: dict[str, Counter] = {}
        histograms: dict[str, Histogram] = {}
        for metric in CATALOGUE.values():
            name, text = metric.name, metric.description
            if metric.kind is Kind.COUNTER:
                counters[name] = meter.create_counter(name, description=text)
            elif metric.kind is Kind.HISTOGRAM:
                histograms[name] = meter.create_histogram(
                    name, description=text, explicit_bucket_boundaries_advisory=metric.buckets
                )
            elif metric.kind is Kind.GAUGE:
                meter.create_observable_gauge(name, [self._callback(metric)], description=text)
            else:
                meter.create_observable_counter(name, [self._callback(metric)], description=text)
        self._counters, self._histograms = counters, histograms
        for metric in CATALOGUE.values():
            # A counter that first appears with its first event shows no increase, and the first
            # event is the one that matters of a counter that should stay at zero.
            if metric.kind is Kind.COUNTER and len(metric.labels) == 1:
                [label] = metric.labels
                for value in label.values or ():
                    counters[metric.name].add(0, {label.name: value})

    def allow(self, label: Label, values: Iterable[str]) -> None:
        """Declare values of a label whose set is known only once the process is wired up."""
        if label.values is not None:
            raise ValueError(f"the values of {label.name} are fixed")
        with self._lock:
            known = self._allowed.get(label.name, frozenset({OTHER}))
            self._allowed[label.name] = known | frozenset(values)

    def watch(self, metric: Metric, read: Reader) -> None:
        """Read ``metric`` from ``read`` at every export; replaces an earlier reader."""
        if metric.kind not in (Kind.GAUGE, Kind.WATCHED_COUNTER):
            raise ValueError(f"{metric.name} is recorded, not watched")
        with self._lock:
            self._readers[metric.name] = read

    # -------------------------------------------------------------------- recording
    def add(self, metric: Metric, amount: float = 1, **labels: str | None) -> None:
        attributes = self.bounded(metric, labels)
        counter = self._counters.get(metric.name)
        if counter is not None and amount > 0:
            counter.add(amount, attributes)

    def observe(self, metric: Metric, value: float, **labels: str | None) -> None:
        attributes = self.bounded(metric, labels)
        histogram = self._histograms.get(metric.name)
        if histogram is not None:
            histogram.record(value, attributes)

    def bounded(self, metric: Metric, labels: Mapping[str, str | None]) -> dict[str, str]:
        """The labels to record: exactly those of the metric, each with a value of its set."""
        unknown = labels.keys() - {label.name for label in metric.labels}
        if unknown:
            raise ValueError(f"{metric.name} has no label {', '.join(sorted(unknown))}")
        bounded: dict[str, str] = {}
        for label in metric.labels:
            value = labels.get(label.name) or NONE
            values = label.values or self._allowed.get(label.name, frozenset())
            bounded[label.name] = value if value in values else OTHER
        return bounded

    # --------------------------------------------------------------------- watching
    def _callback(self, metric: Metric) -> Callable[[CallbackOptions], Iterable[Observation]]:
        def read(_: CallbackOptions) -> Iterable[Observation]:
            return list(self._read(metric))

        return read

    def _read(self, metric: Metric) -> Iterator[Observation]:
        reader = self._readers.get(metric.name)
        if reader is None:
            return
        try:
            readings = list(reader())
        except Exception as error:
            # No value is better than a wrong one: an alert on the missing series says so. The
            # reason is logged once, not at every export.
            if metric.name not in self._failing:
                self._failing.add(metric.name)
                logger.warning(
                    "metrics.reading_failed",
                    metric=metric.name,
                    error_type=describe_exception(error),
                )
            return
        self._failing.discard(metric.name)
        # Two values that are both unknown share the label "other"; their readings are added.
        merged: dict[tuple[tuple[str, str], ...], float] = {}
        for reading in readings:
            labels = tuple(sorted(self.bounded(metric, dict(reading.labels or {})).items()))
            merged[labels] = merged.get(labels, 0.0) + reading.value
        for labels, value in merged.items():
            yield Observation(value, dict(labels))


class ReadingOverdueError(Exception):
    """A reading has not answered for so long that its last value says nothing any more."""


class Background:
    """The latest value of a reading that asks another server.

    The reading runs in a thread of its own. A server that hangs must hold up neither the export
    of metrics nor the other readings: the SDK drops a whole export that takes too long, and
    then the outage would hide the metrics that show it. Several metrics can share one reading.
    """

    # How long an export waits for a reading it has just started, so that the usual quick one is
    # exported at once and not with the next export.
    PATIENCE_SECONDS = 0.5
    # How long after the next reading was due the last value still counts.
    GRACE_SECONDS = 30.0

    def __init__(
        self,
        read: Callable[[], Any],
        *,
        every: float = 10.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._read = read
        self._every = every
        self._clock = clock
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self._due = clock()
        # When the last answer came, and what it was: a value or an exception.
        self._answer: tuple[float, Any, Exception | None] | None = None

    def __call__(self) -> Any:
        with self._lock:
            idle = self._thread is None or not self._thread.is_alive()
            if idle and self._clock() >= self._due:
                self._due = self._clock() + self._every
                self._thread = threading.Thread(target=self._ask, daemon=True)
                self._thread.start()
                self._thread.join(self.PATIENCE_SECONDS)
        answer = self._answer
        if answer is None or self._clock() - answer[0] > self._every + self.GRACE_SECONDS:
            raise ReadingOverdueError
        _, value, error = answer
        if error is not None:
            raise error
        return value

    def _ask(self) -> None:
        value: Any = None
        failure: Exception | None = None
        try:
            value = self._read()
        except Exception as error:
            failure = error  # raised where the value would be used, and reported there
        self._answer = (self._clock(), value, failure)


recorder = Recorder()


def count_boundary_violation(boundary: str) -> None:
    """Report that the second line of defence stopped the backend at a tenant boundary.

    The caller is told that it may not do this, which looks like an ordinary refusal. The log
    line is what leads from the alert to the request that did it.
    """
    recorder.add(BOUNDARY_VIOLATIONS, boundary=boundary)
    logger.error("tenant_boundary.refused", reason=boundary)


def count_refused(reason: str) -> None:
    """Count a request the API refused before doing its work (a limit, not an error).

    ``reason`` is one of the values of :data:`REFUSAL`; call it where the refusal is decided,
    for example ``count_refused("rate_limit")`` before answering 429.
    """
    recorder.add(HTTP_REFUSED, reason=reason)
