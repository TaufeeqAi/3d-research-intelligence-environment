"""OpenTelemetry tracing.

Configured through the standard ``OTEL_*`` variable names, read by app.core.config so they
also work from ``.env``. A tracer provider is always installed so that logs carry trace IDs;
spans are exported only when ``OTEL_EXPORTER_OTLP_ENDPOINT`` is set (for example to the local
collector started by infrastructure/compose.yaml) and ``OTEL_SDK_DISABLED`` is not ``true``.
"""

from fastapi import FastAPI
from opentelemetry import trace
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.instrumentation.sqlalchemy import SQLAlchemyInstrumentor
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from sqlalchemy import Engine

from app import __version__
from app.core.config import Settings

_provider: TracerProvider | None = None


def configure_tracing(settings: Settings) -> TracerProvider:
    """Install the process-wide tracer provider once; later calls return the same provider."""
    global _provider  # one provider per process is the OpenTelemetry model
    if _provider is not None:
        return _provider

    resource = Resource.create(
        {
            "service.name": settings.service_name,
            "service.version": __version__,
            "deployment.environment.name": settings.environment,
        }
    )
    provider = TracerProvider(resource=resource)
    endpoint = settings.otel_exporter_otlp_endpoint
    if endpoint and not settings.otel_sdk_disabled:
        # Imported lazily so the exporter's dependencies load only when they are used.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter

        exporter = OTLPSpanExporter(endpoint=f"{endpoint.rstrip('/')}/v1/traces")
        provider.add_span_processor(BatchSpanProcessor(exporter))
    trace.set_tracer_provider(provider)
    _provider = provider
    return provider


def instrument_app(app: FastAPI, engine: Engine, provider: TracerProvider) -> None:
    FastAPIInstrumentor.instrument_app(
        app,
        tracer_provider=provider,
        # Liveness probes are frequent and uninteresting; readiness is traced (it hits the DB).
        excluded_urls="api/v1/health$",
    )
    instrumentor = SQLAlchemyInstrumentor()  # type: ignore[no-untyped-call]
    if not instrumentor.is_instrumented_by_opentelemetry:
        instrumentor.instrument(engine=engine, tracer_provider=provider)


def shutdown_tracing() -> None:
    if _provider is not None:
        _provider.force_flush()
