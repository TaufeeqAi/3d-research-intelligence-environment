"""Turns the steps of the services into spans and metrics.

A step becomes one span, a child of whatever is running, or of the stored request it follows,
and one observation in the histogram of its kind. Facts become span attributes only when the
redaction allowlist names them, and metric labels only within the closed sets of the catalogue.
"""

import time
from collections.abc import Callable, Iterator, Mapping
from contextlib import contextmanager

from opentelemetry import context as otel_context
from opentelemetry import trace
from opentelemetry.trace import Span, Status, StatusCode, Tracer

from app.application.observation import Fact, Step, StepRecord
from app.core import metrics
from app.core.metrics import Metric, Recorder, recorder
from app.core.telemetry import remote_context
from app.domain.common.errors import DomainError, UnavailableError
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass

# The histogram each step is observed in, and its labels, each named like the fact it is taken
# from. A job is measured from its upload, across all the times a worker had it in hand, so
# its observation comes from a fact instead of the step's own duration.
SINCE_UPLOAD = "seconds_since_upload"
_HISTOGRAMS: Mapping[Step, tuple[Metric, tuple[str, ...]]] = {
    Step.INGESTION_JOB: (metrics.JOB_SECONDS, ("outcome", "failure_class")),
    Step.INGESTION_STAGE: (
        metrics.STAGE_SECONDS,
        ("stage", "outcome", "failure_class"),
    ),
    Step.RETRIEVAL: (metrics.RETRIEVAL_SECONDS, ("outcome",)),
    Step.RETRIEVAL_PATH: (metrics.RETRIEVAL_PATH_SECONDS, ("path", "outcome")),
    Step.ANSWER: (metrics.ANSWER_SECONDS, ("outcome", "failure_class")),
    Step.ANSWER_STEP: (metrics.ANSWER_STEP_SECONDS, ("step", "outcome")),
    Step.COMMUNITY_BUILD: (metrics.BUILD_SECONDS, ("outcome", "failure_class")),
}
FAILED = "failed"
REFUSED = "refused"


def failure_class_of(error: BaseException) -> str:
    if isinstance(error, IngestionFailure):
        return error.failure_class.value
    if isinstance(error, UnavailableError):
        return FailureClass.PROVIDER_ERROR.value
    if isinstance(error, DomainError):
        return FailureClass.INVALID_INPUT.value
    return FailureClass.INTERNAL_ERROR.value


class _Record:
    def __init__(self, span: Span, facts: Mapping[str, Fact]) -> None:
        self._span = span
        self.facts: dict[str, Fact] = {}
        self.note(**facts)

    def note(self, **facts: Fact) -> None:
        for name, value in facts.items():
            if value is None:
                continue
            self.facts[name] = value
            self._span.set_attribute(f"research.{name}", value)

    def text(self, name: str) -> str | None:
        value = self.facts.get(name)
        return None if value is None else str(value)


class OpenTelemetryObserver:
    def __init__(
        self,
        tracer: Tracer | None = None,
        *,
        measurements: Recorder = recorder,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._tracer = tracer or trace.get_tracer("app")
        self._metrics = measurements
        self._clock = clock

    @contextmanager
    def step(
        self, step: Step, /, *, follows: str | None = None, **facts: Fact
    ) -> Iterator[StepRecord]:
        started = self._clock()
        remote = remote_context(follows)
        token = otel_context.attach(remote) if remote is not None else None
        try:
            with self._tracer.start_as_current_span(
                step.value, record_exception=False, set_status_on_exception=False
            ) as span:
                record = _Record(span, facts)
                try:
                    yield record
                except BaseException as error:
                    self._interrupted(span, record, error)
                    raise
                finally:
                    if record.text("outcome") == FAILED:
                        span.set_status(Status(StatusCode.ERROR))
                    self._observe(step, record, self._clock() - started)
        finally:
            if token is not None:
                otel_context.detach(token)

    @staticmethod
    def _interrupted(span: Span, record: _Record, error: BaseException) -> None:
        """A step that ended with an exception, unless it already said how it ended (some
        exceptions are signals, such as waiting for the search index)."""
        if record.text("outcome") is not None:
            return
        # The caller's mistake is not a failure of the step.
        mistake = isinstance(error, DomainError) and not isinstance(
            error, (IngestionFailure, UnavailableError)
        )
        record.note(outcome=REFUSED if mistake else FAILED, failure_class=failure_class_of(error))
        span.add_event("exception", {"exception.type": type(error).__qualname__})

    def _observe(self, step: Step, record: _Record, seconds: float) -> None:
        found = _HISTOGRAMS.get(step)
        if found is None:
            return
        metric, labels = found
        if step is Step.INGESTION_JOB:
            total = record.facts.get(SINCE_UPLOAD)
            if not isinstance(total, float):
                return  # the job is not finished: a worker will have it in hand again
            seconds = total
        self._metrics.observe(metric, seconds, **{name: record.text(name) for name in labels})
