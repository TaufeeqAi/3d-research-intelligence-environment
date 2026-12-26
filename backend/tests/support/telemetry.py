"""Keeps in memory everything this process would send to the collector, after redaction."""

import json
import logging
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

import structlog
from opentelemetry.sdk.logs.export import InMemoryLogRecordExporter
from opentelemetry.sdk.metrics import MeterProvider
from opentelemetry.sdk.metrics.export import InMemoryMetricReader
from opentelemetry.sdk.trace import ReadableSpan, TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter

from app.core.config import Settings
from app.core.logging import (
    OtlpLogHandler,
    configure_logging,
    log_formatter,
    otlp_log_provider,
)
from app.core.metrics import Metric, Recorder, recorder
from app.core.telemetry import RedactingSpanExporter


class _Lines(logging.Handler):
    """The JSON lines that would be written to standard output."""

    def __init__(self) -> None:
        super().__init__(logging.NOTSET)
        self.lines: list[str] = []
        self.setFormatter(log_formatter(structlog.processors.JSONRenderer()))

    def emit(self, record: logging.LogRecord) -> None:
        self.lines.append(self.format(record))


class _Raw(logging.Handler):
    """The same records as their authors wrote them."""

    def __init__(self) -> None:
        super().__init__(logging.NOTSET)
        self.records: list[str] = []

    def emit(self, record: logging.LogRecord) -> None:
        error = record.exc_info[1] if record.exc_info else None
        self.records.append(f"{record.getMessage()} {error}")


class Telemetry:
    def __init__(self) -> None:
        self._spans = InMemorySpanExporter()
        self.span_processor = SimpleSpanProcessor(RedactingSpanExporter(self._spans))
        self._reader = InMemoryMetricReader()
        self._console = _Lines()
        self._log_exporter = InMemoryLogRecordExporter()
        self._log_provider = otlp_log_provider(Settings(_env_file=None), self._log_exporter)
        self._raw = _Raw()
        self.handlers: tuple[logging.Handler, ...] = (
            self._raw,
            self._console,
            OtlpLogHandler(self._log_provider),
        )

    def install(self, measurements: Recorder) -> None:
        measurements.install(MeterProvider([self._reader]))

    # ------------------------------------------------------------------------ what was sent
    @property
    def spans(self) -> list[ReadableSpan]:
        return list(self._spans.get_finished_spans())

    def spans_named(self, name: str) -> list[ReadableSpan]:
        return [span for span in self.spans if span.name == name]

    @property
    def log_records(self) -> list[dict[str, Any]]:
        """The lines of standard output, parsed."""
        return [json.loads(line) for line in self._console.lines]

    @property
    def before_redaction(self) -> list[str]:
        return self._raw.records

    def records_of(self, logger: str) -> list[dict[str, Any]]:
        return [record for record in self.log_records if record.get("logger") == logger]

    @property
    def exported_logs(self) -> list[str]:
        self._log_provider.force_flush()
        return [str(item.log_record.body) for item in self._log_exporter.get_finished_logs()]

    def points(self, metric: Metric | str) -> list[tuple[Mapping[str, Any], Any]]:
        """The labels and the data point of every series of a metric."""
        name = metric if isinstance(metric, str) else metric.name
        return [
            (dict(point.attributes or {}), point)
            for found, point in self._all_points()
            if found == name
        ]

    def values(self, metric: Metric, **labels: str) -> list[float]:
        """The values of the series with these labels; a histogram's value is its count."""
        return [
            float(point.count if hasattr(point, "count") else point.value)
            for found, point in self.points(metric)
            if labels.items() <= found.items()
        ]

    def _all_points(self) -> Iterator[tuple[str, Any]]:
        data = self._reader.get_metrics_data()
        for resource in data.resource_metrics if data is not None else ():
            for scope in resource.scope_metrics:
                for metric in scope.metrics:
                    for point in metric.data.data_points:
                        yield metric.name, point

    def everything(self) -> str:
        """All of it as one text, for a search for something that must not be there."""
        points = [f"{name} {dict(point.attributes or {})}" for name, point in self._all_points()]
        return "\n".join(
            [
                *(span.to_json(indent=None) for span in self.spans),
                *self._console.lines,
                *self.exported_logs,
                *points,
            ]
        )


@contextmanager
def captured(
    provider: TracerProvider, *, level: int = logging.DEBUG, measurements: Recorder = recorder
) -> Iterator[Telemetry]:
    """Collects the telemetry of the block. Every logger is opened up to ``level``, also those
    of libraries, so that what is not logged at the configured level is checked as well."""
    configure_logging(Settings(_env_file=None, log_format="json"))
    telemetry = Telemetry()
    provider.add_span_processor(telemetry.span_processor)
    telemetry.install(measurements)
    root = logging.getLogger()
    before = (root.handlers, root.level)
    levels = {
        logger: logger.level
        for logger in list(logging.Logger.manager.loggerDict.values())
        if isinstance(logger, logging.Logger)
    }
    root.handlers = [*root.handlers, *telemetry.handlers]
    root.setLevel(level)
    for logger in levels:
        logger.setLevel(logging.NOTSET)
    try:
        yield telemetry
    finally:
        root.handlers = before[0]
        root.setLevel(before[1])
        for logger, original in levels.items():
            logger.setLevel(original)
        # A processor cannot be removed; one that is shut down exports nothing more.
        telemetry.span_processor.shutdown()
