"""Steps of the services become spans and metrics, and work done later joins the trace of the
request that asked for it."""

import logging
from collections.abc import Iterator

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.sampling import ParentBased
from opentelemetry.trace import SpanKind, StatusCode

from app.application.observation import Step
from app.core import metrics
from app.core.metrics import Recorder
from app.core.telemetry import WorkSampler, current_traceparent, remote_context
from app.domain.common.errors import InvalidInputError, UnavailableError
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.observability.observer import OpenTelemetryObserver
from tests.support.telemetry import Telemetry, captured

MARKER = "zq-marker-7f3a"


@pytest.fixture
def provider() -> TracerProvider:
    return TracerProvider(sampler=ParentBased(root=WorkSampler()))


@pytest.fixture
def measurements() -> Recorder:
    return Recorder()


@pytest.fixture
def telemetry(provider: TracerProvider, measurements: Recorder) -> Iterator[Telemetry]:
    with captured(provider, level=logging.INFO, measurements=measurements) as collected:
        yield collected


@pytest.fixture
def observer(
    provider: TracerProvider, measurements: Recorder, telemetry: Telemetry
) -> OpenTelemetryObserver:
    return OpenTelemetryObserver(provider.get_tracer("test"), measurements=measurements)


# --------------------------------------------------------------------------------------- steps
def test_a_step_is_one_span_and_one_measurement(
    observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    with observer.step(Step.INGESTION_STAGE, stage="PARSING") as record:
        record.note(outcome="completed", title=MARKER)

    [span] = telemetry.spans
    assert (span.name, dict(span.attributes or {})) == (
        "ingestion.stage",
        {"research.stage": "PARSING", "research.outcome": "completed"},
    )
    [(labels, point)] = telemetry.points(metrics.STAGE_SECONDS)
    assert labels == {"stage": "PARSING", "outcome": "completed", "failure_class": "none"}
    assert point.count == 1


def test_a_step_that_raises_is_recorded_as_failed_with_its_class(
    observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    for error in (
        IngestionFailure(FailureClass.TIMEOUT, MARKER),
        UnavailableError(MARKER),
        RuntimeError(MARKER),
    ):
        with pytest.raises(type(error)), observer.step(Step.ANSWER):
            raise error

    assert {labels["failure_class"] for labels, _ in telemetry.points(metrics.ANSWER_SECONDS)} == {
        "timeout",
        "provider_error",
        "internal_error",
    }
    assert all(span.status.status_code is StatusCode.ERROR for span in telemetry.spans)
    assert MARKER not in telemetry.everything()


def test_a_mistake_of_the_caller_is_not_a_failure_of_the_service(
    observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    with pytest.raises(InvalidInputError), observer.step(Step.ANSWER):
        raise InvalidInputError(MARKER)

    assert telemetry.values(metrics.ANSWER_SECONDS, outcome="refused") == [1]
    assert telemetry.values(metrics.ANSWER_SECONDS, outcome="failed") == []
    assert telemetry.spans[0].status.status_code is not StatusCode.ERROR


def test_a_job_is_measured_from_its_upload_once_it_is_finished(
    observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    with observer.step(Step.INGESTION_JOB) as record:
        record.note(outcome="waiting")
    assert telemetry.points(metrics.JOB_SECONDS) == []

    with observer.step(Step.INGESTION_JOB) as record:
        record.note(outcome="completed", seconds_since_upload=90.0)
    [(_, point)] = telemetry.points(metrics.JOB_SECONDS)
    assert (point.count, point.sum) == (1, 90.0)


# -------------------------------------------------------------------------------------- traces
def test_work_done_later_joins_the_trace_of_the_request(
    provider: TracerProvider, observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    with provider.get_tracer("api").start_as_current_span("POST /papers", kind=SpanKind.SERVER):
        stored = current_traceparent()
    with observer.step(Step.INGESTION_JOB, follows=stored):
        pass

    [request] = telemetry.spans_named("POST /papers")
    [job] = telemetry.spans_named("ingestion.job")
    assert job.context.trace_id == request.context.trace_id
    assert job.parent is not None
    assert job.parent.span_id == request.context.span_id


@pytest.mark.parametrize("stored", [None, "", "not a trace context", f"00-{'0' * 32}-1-01"])
def test_a_missing_or_broken_trace_context_starts_a_new_trace(
    stored: str | None, observer: OpenTelemetryObserver, telemetry: Telemetry
) -> None:
    assert remote_context(stored) is None
    with observer.step(Step.INGESTION_JOB, follows=stored):
        pass
    assert telemetry.spans[0].parent is None


def test_without_a_request_there_is_no_trace_context_to_store() -> None:
    assert not trace.get_current_span().get_span_context().is_valid
    assert current_traceparent() is None


def test_a_statement_outside_any_work_starts_no_trace(
    provider: TracerProvider, telemetry: Telemetry
) -> None:
    tracer = provider.get_tracer("test")
    with tracer.start_as_current_span("SELECT research", kind=SpanKind.CLIENT):
        pass
    assert telemetry.spans == []

    with (
        tracer.start_as_current_span("ingestion.job"),
        tracer.start_as_current_span("SELECT research", kind=SpanKind.CLIENT),
    ):
        pass
    assert [span.name for span in telemetry.spans] == ["SELECT research", "ingestion.job"]
