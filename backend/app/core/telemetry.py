"""OpenTelemetry set-up: traces, metrics and logs of one process.

Configured through the standard ``OTEL_*`` variable names, read by app.core.config so they
also work from ``.env``. A tracer provider is always installed so that logs carry trace IDs.
Spans, metrics and log records leave the process only when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set
(for example to the local collector started by infrastructure/compose.yaml) and
``OTEL_SDK_DISABLED`` is not ``true``; they go to the collector, which decides where they are
kept (ADR-033). What may be in them is enforced by :mod:`app.core.redaction`.

Traces continue across processes: work that is stored for later carries the ``traceparent`` of
the request that asked for it (:func:`current_traceparent`), and the worker joins that trace
(:func:`remote_context`).
"""

from collections.abc import Sequence

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.context import Context
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.metrics import NoOpMeterProvider
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor, SpanExporter, SpanExportResult
from opentelemetry.sdk.trace.sampling import (
    ALWAYS_ON,
    Decision,
    ParentBased,
    Sampler,
    SamplingResult,
)
from opentelemetry.trace import Link, SpanKind, TraceState
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from opentelemetry.util.types import Attributes
from sqlalchemy import Engine

from app.core.config import Settings
from app.core.logging import flush_logs
from app.core.metrics import recorder
from app.core.otlp import export_endpoint, service_resource
from app.core.redaction import redact_span

TRACEPARENT = "traceparent"
# How long the end of a process may wait for the collector.
_FLUSH_MILLISECONDS = 5_000

_provider: TracerProvider | None = None
_meter_provider: MeterProvider | None = None
_propagator = TraceContextTextMapPropagator()


# ------------------------------------------------------------------------------------- traces
class RedactingSpanExporter(SpanExporter):
    """Strips every span to what may be exported before handing it on (SEC-OB-1)."""

    def __init__(self, exporter: SpanExporter) -> None:
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        return self._exporter.export([redact_span(span) for span in spans])

    def shutdown(self) -> None:
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30_000) -> bool:
        return self._exporter.force_flush(timeout_millis)


class WorkSampler(Sampler):
    """Starts a trace for a request or a piece of work, not for a statement on its own.

    A database statement outside both is a worker polling its queues, a readiness probe or a
    gauge being read: thousands a day that nobody would look for.
    """

    def should_sample(
        self,
        parent_context: Context | None,
        trace_id: int,
        name: str,
        kind: SpanKind | None = None,
        attributes: Attributes = None,
        links: Sequence[Link] | None = None,
        trace_state: TraceState | None = None,
    ) -> SamplingResult:
        if kind is SpanKind.CLIENT:
            return SamplingResult(Decision.DROP)
        return ALWAYS_ON.should_sample(
            parent_context, trace_id, name, kind, attributes, links, trace_state
        )

    def get_description(self) -> str:
        return "WorkSampler"


def configure_tracing(settings: Settings) -> TracerProvider:
    """Install the process-wide tracer provider once; later calls return the same provider."""
    global _provider  # one provider per process is the OpenTelemetry model
    if _provider is not None:
        return _provider

    # Every trace is sent; the collector keeps all that failed and a share of the others.
    provider = TracerProvider(
        resource=service_resource(settings), sampler=ParentBased(root=WorkSampler())
    )
    endpoint = export_endpoint(settings)
    if endpoint is not None:
        # Imported lazily so the exporter's dependencies load only when they are used.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=f"{endpoint}/v1/traces")
        provider.add_span_processor(BatchSpanProcessor(RedactingSpanExporter(exporter)))
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def current_traceparent() -> str | None:
    """The W3C trace context of the current span, to be stored with work done later."""
    carrier: dict[str, str] = {}
    _propagator.inject(carrier)
    return carrier.get(TRACEPARENT)


def remote_context(traceparent: str | None) -> Context | None:
    """The context a stored ``traceparent`` stands for; None when there is none or it is not
    well formed, which starts a new trace."""
    if not traceparent:
        return None
    context = _propagator.extract({TRACEPARENT: traceparent}, context=Context())
    return context if trace.get_current_span(context).get_span_context().is_valid else None


# ------------------------------------------------------------------------------------ metrics
def configure_metrics(settings: Settings) -> None:
    """Export the metrics of ``app.core.metrics`` when there is a collector to send them to."""
    global _meter_provider  # one provider per process is the OpenTelemetry model
    endpoint = export_endpoint(settings)
    if _meter_provider is not None or endpoint is None:
        return
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

    reader = PeriodicExportingMetricReader(
        OTLPMetricExporter(endpoint=f"{endpoint}/v1/metrics"),
        export_interval_millis=settings.metrics_interval_seconds * 1000,
    )
    _meter_provider = MeterProvider([reader], resource=service_resource(settings))
    recorder.install(_meter_provider)


def export_metrics_once(settings: Settings) -> None:
    """Export what is being watched now, for a command that is about to end. The result of the
    command does not depend on it: without a collector it gives up after a few seconds."""
    endpoint = export_endpoint(settings)
    if endpoint is None:
        return
    from opentelemetry.exporter.otlp.proto.http.metric_exporter import OTLPMetricExporter
    from opentelemetry.sdk.metrics.export import PeriodicExportingMetricReader

    exporter = OTLPMetricExporter(
        endpoint=f"{endpoint}/v1/metrics", timeout=_FLUSH_MILLISECONDS / 1000
    )
    provider = MeterProvider(
        [PeriodicExportingMetricReader(exporter)],
        resource=service_resource(settings),
        shutdown_on_exit=False,
    )
    recorder.install(provider)
    provider.shutdown(timeout_millis=_FLUSH_MILLISECONDS)


# ---------------------------------------------------------------------------- instrumentation
def instrument_engine(engine: Engine, provider: TracerProvider) -> None:
    """Trace the statements of ``engine``. The instrumentation follows one engine per process,
    so a newer engine (a test's application) takes over from an older one."""
    instrumentor = SQLAlchemyInstrumentor()  # type: ignore[no-untyped-call]
    if instrumentor.is_instrumented_by_opentelemetry:
        instrumentor.uninstrument()
    # The library's own metrics are not in the catalogue and name the pool by its address.
    instrumentor.instrument(
        engine=engine, tracer_provider=provider, meter_provider=NoOpMeterProvider()
    )


def instrument_app(app: FastAPI, engine: Engine, provider: TracerProvider) -> None:
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        meter_provider=NoOpMeterProvider(),
        # Liveness probes are frequent and uninteresting; readiness is traced (it hits the DB).
        excluded_urls="api/v1/health$",
        # One span for each chunk of a streamed answer or file says nothing.
        exclude_spans=["receive", "send"],
    )
    instrument_engine(engine, provider)


def flush_telemetry() -> None:
    """Send what is still buffered, because the process is about to end. Bounded, so that an
    unreachable collector cannot hold up a shutdown."""
    if _provider is not None:
        _provider.force_flush(_FLUSH_MILLISECONDS)
    if _meter_provider is not None:
        _meter_provider.force_flush(_FLUSH_MILLISECONDS)
    flush_logs(_FLUSH_MILLISECONDS)
