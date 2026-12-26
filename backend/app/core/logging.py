"""Structured logging.

All log records (ours and those of libraries such as uvicorn) go through structlog and are
rendered as JSON lines or as readable console output. Every record carries the request ID and,
when a span is active, the OpenTelemetry trace and span IDs so logs and traces can be joined.
When a collector is configured, the same records are also sent to it by OTLP, which works the
same for a process on the host and in a container on any platform.

Logs must not contain paper text, prompts, model outputs or question text
(docs/security/security-and-data-governance.md, SEC-OB-1). :mod:`app.core.redaction` enforces it
on both ways out. Libraries log from WARNING upwards whatever ``RESEARCH_LOG_LEVEL`` says: at
lower levels HTTP clients and provider SDKs write whole requests.
"""

import logging
import sys

import structlog
from opentelemetry import trace
from opentelemetry.logs import SeverityNumber
from opentelemetry.sdk.logs import LoggerProvider
from opentelemetry.sdk.logs.export import BatchLogRecordProcessor, LogRecordExporter
from structlog.types import EventDict, Processor, WrappedLogger

from app.core.config import Settings
from app.core.otlp import export_endpoint, service_resource
from app.core.redaction import redact_exception, redact_fields, redact_stdlib_message

# The application's own loggers; the worker and the command line run as __main__.
_OWN_LOGGERS = ("app", "__main__")
# Libraries whose start-up and shutdown messages are worth reading.
_INFORMATIVE_LOGGERS = ("uvicorn", "uvicorn.error", "alembic")
# What the export of log records itself logs is not exported: it would feed on itself.
_EXPORT_LOGGERS = ("opentelemetry", "urllib3", "requests")
_SEVERITIES = (
    (logging.CRITICAL, SeverityNumber.FATAL),
    (logging.ERROR, SeverityNumber.ERROR),
    (logging.WARNING, SeverityNumber.WARN),
    (logging.INFO, SeverityNumber.INFO),
)

_log_provider: LoggerProvider | None = None


def _add_trace_context(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    span_context = trace.get_current_span().get_span_context()
    if span_context.is_valid:
        event_dict["trace_id"] = format(span_context.trace_id, "032x")
        event_dict["span_id"] = format(span_context.span_id, "016x")
    return event_dict


def _shared_processors() -> list[Processor]:
    return [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_logger_name,
        structlog.stdlib.add_log_level,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        _add_trace_context,
    ]


def log_formatter(renderer: Processor) -> logging.Formatter:
    """Renders records with everything removed that telemetry must not contain."""
    return structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=[redact_stdlib_message, *_shared_processors()],
        pass_foreign_args=True,
        processors=[
            redact_exception,
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            redact_fields,
            renderer,
        ],
    )


class OtlpLogHandler(logging.Handler):
    """Sends rendered, redacted records to an OpenTelemetry logger provider."""

    def __init__(self, provider: LoggerProvider) -> None:
        super().__init__()
        self._logger = provider.get_logger("app")
        self.setFormatter(log_formatter(structlog.processors.JSONRenderer()))

    def emit(self, record: logging.LogRecord) -> None:
        if record.name.split(".", 1)[0] in _EXPORT_LOGGERS:
            return
        try:
            severity = next(
                (number for level, number in _SEVERITIES if record.levelno >= level),
                SeverityNumber.DEBUG,
            )
            # The trace and span of the current context are added by the SDK.
            self._logger.emit(
                timestamp=int(record.created * 1_000_000_000),
                severity_number=severity,
                severity_text=record.levelname,
                body=self.format(record),
            )
        except Exception:
            self.handleError(record)


def otlp_log_provider(settings: Settings, exporter: LogRecordExporter) -> LoggerProvider:
    provider = LoggerProvider(resource=service_resource(settings))
    provider.add_log_record_processor(BatchLogRecordProcessor(exporter))
    return provider


def _otlp_provider(settings: Settings) -> LoggerProvider | None:
    """The process-wide log exporter, or None when there is no collector."""
    global _log_provider  # one provider per process is the OpenTelemetry model
    endpoint = export_endpoint(settings)
    if endpoint is None:
        return None
    if _log_provider is None:
        from opentelemetry.exporter.otlp.proto.http.log_exporter import OTLPLogExporter

        _log_provider = otlp_log_provider(settings, OTLPLogExporter(endpoint=f"{endpoint}/v1/logs"))
    return _log_provider


def flush_logs(timeout_milliseconds: int) -> None:
    if _log_provider is not None:
        _log_provider.force_flush(timeout_milliseconds)


def configure_logging(settings: Settings) -> None:
    structlog.configure(
        processors=[
            *_shared_processors(),
            structlog.stdlib.ProcessorFormatter.wrap_for_formatter,
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    console = logging.StreamHandler(sys.stdout)
    console.setFormatter(
        log_formatter(
            structlog.processors.JSONRenderer()
            if settings.log_format == "json"
            else structlog.dev.ConsoleRenderer()
        )
    )
    handlers: list[logging.Handler] = [console]
    provider = _otlp_provider(settings)
    if provider is not None:
        handlers.append(OtlpLogHandler(provider))

    level = settings.log_level.upper()
    root = logging.getLogger()
    root.handlers = handlers
    root.setLevel(max(logging.WARNING, logging.getLevelNamesMapping()[level]))
    for name in _OWN_LOGGERS:
        logging.getLogger(name).setLevel(level)

    # Route uvicorn's loggers through the root handler; request logging is done by
    # app.api.middleware.RequestContextMiddleware, so uvicorn's access log is silenced.
    for name in _INFORMATIVE_LOGGERS:
        logger = logging.getLogger(name)
        logger.handlers = []
        logger.propagate = True
        logger.setLevel(level)
    logging.getLogger("uvicorn.access").disabled = True


def get_logger(name: str) -> structlog.stdlib.BoundLogger:
    logger: structlog.stdlib.BoundLogger = structlog.stdlib.get_logger(name)
    return logger
