"""What may leave this process as telemetry (SEC-OB-1, SEC-OB-2).

Paper text, prompts, model outputs, questions and personal data must not reach logs, traces or
metrics. Reviewing every log call and every library is not enough to keep that promise, so it is
enforced here, at the last step before anything is written or exported, by allowlists:

* a log record keeps only the fields named in :data:`LOG_FIELDS`; others are withheld;
* a record of a library keeps its message template and loses the arguments, because a library
  may format anything into them;
* an exception keeps its type, where it was raised and codes such as an SQLSTATE, never its
  message: messages repeat SQL parameters, provider replies and document text;
* a span keeps only the attributes named in :data:`SPAN_ATTRIBUTES`, and SQL without literals.

Adding a name to one of these sets is the review that ADR-015 asks for: add it only when its
value can never be text that a person or a document wrote.

There is no debug capture of prompts or outputs (SEC-OB-3); see docs/operations/observability.md.
"""

import logging
import re
import sys
import traceback
from collections.abc import Iterator, Mapping
from types import TracebackType
from typing import Any

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.trace import Status, StatusCode
from structlog.types import EventDict, WrappedLogger

from app.domain.common.errors import DomainError

WITHHELD = "[withheld]"

# Fields a log record may carry besides the message name.
LOG_FIELDS = frozenset(
    {
        # added by the logging set-up
        "event", "level", "logger", "timestamp", "trace_id", "span_id", "request_id",
        "exception", "error_type", "withheld",
        # identifiers
        "deletion_id", "event_id", "export_id", "index_id", "job_id", "paper_version_id",
        "project_id", "tenant_id", "work_id", "worker_id", "workspace_id",
        # names from closed vocabularies, codes, counts and times
        "algorithm", "attempt", "auth_mode", "claim", "community_level", "count", "dependency",
        "duration_ms", "environment", "errno", "event_type", "failure_class", "failures", "keys",
        "kid", "method", "metric", "operation", "path", "reason", "retry_in_seconds", "route",
        "signal", "sqlstate", "stage", "state", "status", "step", "transient", "version",
        "work_kind",
    }
)  # fmt: skip

# Fields that quote an access token before it was verified: whoever calls the API chooses them.
_UNVERIFIED_FIELDS = frozenset({"algorithm", "kid"})
# "exception" is built here and "event" is a constant or a template; everything else is a name, a
# code or an identifier, and longer than this is none of them.
_UNLIMITED_FIELDS = frozenset({"event", "exception"})
_MAX_FIELD = 200

# Attributes a span may carry. Both spellings of the HTTP and database conventions are listed,
# so that changing OTEL_SEMCONV_STABILITY_OPT_IN neither leaks nor blinds. Left out on purpose:
# URLs and query strings (they carry search text), client addresses and user agents (personal
# data), exception messages.
SPAN_ATTRIBUTES = frozenset(
    {
        "http.method", "http.request.method", "http.route", "http.status_code",
        "http.response.status_code", "http.scheme", "url.scheme", "error.type",
        "db.system", "db.system.name", "db.operation", "db.operation.name", "db.name",
        "db.namespace", "db.statement", "db.query.text",
        # this application's own steps
        "research.attempt", "research.candidates", "research.direction", "research.empty",
        "research.event_id", "research.event_type", "research.failure_class",
        "research.index_id", "research.input_tokens", "research.job_id", "research.model",
        "research.outcome", "research.output_tokens", "research.paper_version_id",
        "research.passages", "research.path", "research.project_id", "research.provider",
        "research.run_id", "research.stage", "research.statements", "research.step",
        "research.supported", "research.task", "research.tenant_id", "research.workspace_id",
    }
)  # fmt: skip
_SQL_ATTRIBUTES = frozenset({"db.statement", "db.query.text"})
_MAX_SQL = 2000
_MAX_ATTRIBUTE = 200

# Libraries whose messages describe the process, not its data: start-up and shutdown lines and
# export failures. Everything else keeps only its message template.
PLAIN_LOGGERS = ("uvicorn", "opentelemetry", "alembic")
_OWN_LOGGERS = ("app", "__main__")

_SQL_LITERAL = re.compile(r"'(?:[^']|'')*'")
_TEMPLATE_FIELD = re.compile(r"(\w+)=%[sdrf]")
_PLACEHOLDER = re.compile(r"%(?:\(\w+\))?[-#0 +]*\d*(?:\.\d+)?[a-zA-Z]")
_CODE = re.compile(r"[A-Za-z0-9_.:=-]{1,64}")
_TYPE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{0,99}")


# ------------------------------------------------------------------------------ exceptions
def _codes(error: BaseException) -> Iterator[str]:
    """Machine-readable facts of an exception that cannot hold content."""
    if isinstance(error, DomainError):
        yield type(error).code
    failure_class = getattr(getattr(error, "failure_class", None), "value", None)
    if isinstance(failure_class, str) and _CODE.fullmatch(failure_class):
        yield f"failure_class={failure_class}"
    for name in ("status_code", "code"):  # HTTP clients
        value = getattr(error, name, None)
        if isinstance(value, int) and not isinstance(value, bool):
            yield f"status={value}"
            break
    original = getattr(error, "orig", None) or error
    sqlstate = getattr(original, "sqlstate", None)
    if isinstance(sqlstate, str) and re.fullmatch(r"[0-9A-Z]{5}", sqlstate):
        yield f"sqlstate={sqlstate}"
        constraint = getattr(getattr(original, "diag", None), "constraint_name", None)
        if isinstance(constraint, str) and _CODE.fullmatch(constraint):
            yield f"constraint={constraint}"


def describe_exception(error: BaseException) -> str:
    """The exception's type and codes, without its message: ``IntegrityError (sqlstate=23505)``.

    This is also what is stored in ``outbox_events.last_error``, which operators read across
    tenants.
    """
    codes = ", ".join(_codes(error))
    name = type(error).__qualname__
    return f"{name} ({codes})" if codes else name


def _chain(error: BaseException) -> Iterator[tuple[str, BaseException]]:
    """The exception and what led to it, outermost first."""
    seen: set[int] = set()
    relation = ""
    current: BaseException | None = error
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        yield relation, current
        if current.__cause__ is not None:
            relation, current = "caused by ", current.__cause__
        elif current.__context__ is not None and not current.__suppress_context__:
            relation, current = "while handling ", current.__context__
        else:
            current = None


def _frames(trace: TracebackType | None) -> Iterator[str]:
    # The module name instead of the file path: a path on a developer's machine names a person.
    for frame, line in traceback.walk_tb(trace):
        module = frame.f_globals.get("__name__", "?")
        yield f"  at {module}:{line} in {frame.f_code.co_name}"


def safe_traceback(error: BaseException) -> str:
    """Where an exception and its causes were raised, without their messages."""
    lines: list[str] = []
    for relation, current in _chain(error):
        lines.append(f"{relation}{describe_exception(current)}")
        lines.extend(_frames(current.__traceback__))
        if isinstance(current, BaseExceptionGroup):
            for member in current.exceptions:
                lines.extend(f"  | {line}" for line in safe_traceback(member).splitlines())
    return "\n".join(lines)


# -------------------------------------------------------------------------------- log records
def _exception_of(info: object) -> BaseException | None:
    if isinstance(info, BaseException):
        return info
    if isinstance(info, tuple) and len(info) == 3 and isinstance(info[1], BaseException):
        return info[1]
    if info is True:
        return sys.exc_info()[1]
    return None


def redact_exception(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Replace structlog's ``format_exc_info``, whose text contains exception messages."""
    error = _exception_of(event_dict.pop("exc_info", None))
    event_dict.pop("stack_info", None)
    if error is not None:
        event_dict["error_type"] = type(error).__qualname__
        event_dict["exception"] = safe_traceback(error)
    return event_dict


def _starts_with(name: str, prefixes: tuple[str, ...]) -> bool:
    return any(name == prefix or name.startswith(f"{prefix}.") for prefix in prefixes)


def redact_stdlib_message(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Decide what of a record made with the standard library's ``logging`` may be shown.

    Runs before the record's fields are checked. The application writes messages such as
    ``"ingestion.stage_failed job_id=%s stage=%s"``; those become fields, which are checked like
    any other. A library's message is reduced to its template, and withheld entirely when it was
    formatted before it was logged, because then its text cannot be told from its data.
    """
    # ProcessorFormatter(pass_foreign_args=True) puts the arguments here.
    arguments = event_dict.pop("positional_args", None)
    record = event_dict.get("_record")
    if not isinstance(record, logging.LogRecord):
        return event_dict
    template = record.msg
    if _starts_with(record.name, PLAIN_LOGGERS):
        return event_dict
    if not isinstance(template, str):
        event_dict["event"] = WITHHELD
        return event_dict
    if _starts_with(record.name, _OWN_LOGGERS):
        names = _TEMPLATE_FIELD.findall(template)
        if not arguments:
            return event_dict
        if isinstance(arguments, tuple) and len(names) == len(arguments):
            event_dict["event"] = _TEMPLATE_FIELD.sub("", template).strip()
            for name, value in zip(names, arguments, strict=True):
                event_dict[name] = value if isinstance(value, (int, float)) else str(value)
            return event_dict
        event_dict["event"] = _PLACEHOLDER.sub(WITHHELD, template)
        return event_dict
    event_dict["event"] = _PLACEHOLDER.sub(WITHHELD, template) if arguments else WITHHELD
    return event_dict


def redact_fields(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """Drop every field that is not known to be free of content, and say which ones."""
    unknown = sorted(name for name in event_dict if name not in LOG_FIELDS)
    for name in unknown:
        del event_dict[name]
    for name, value in event_dict.items():
        if not isinstance(value, str) or name in _UNLIMITED_FIELDS:
            continue
        if name in _UNVERIFIED_FIELDS and not _CODE.fullmatch(value):
            event_dict[name] = WITHHELD
        else:
            event_dict[name] = value[:_MAX_FIELD]
    if unknown:
        event_dict["withheld"] = unknown
    return event_dict


# -------------------------------------------------------------------------------------- spans
def scrub_sql(statement: str) -> str:
    """The statement without string literals. Values are bound as parameters and never part of
    it; this covers a statement that has one written into it all the same."""
    return _SQL_LITERAL.sub("'?'", statement)[:_MAX_SQL]


def _attributes(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    kept: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        if key not in SPAN_ATTRIBUTES:
            continue
        if isinstance(value, str):
            kept[key] = scrub_sql(value) if key in _SQL_ATTRIBUTES else value[:_MAX_ATTRIBUTE]
        elif isinstance(value, (bool, int, float)):
            kept[key] = value
    return kept


def _event(event: Event) -> Event:
    """An event keeps its name and, for an exception, the type only."""
    kind = (event.attributes or {}).get("exception.type")
    attributes = {"exception.type": kind} if isinstance(kind, str) else {}
    return Event(event.name, attributes, event.timestamp)


def redact_span(span: ReadableSpan) -> ReadableSpan:
    """A copy of a finished span with only what may be exported."""
    status = span.status
    if status.status_code is StatusCode.ERROR:
        # The SDK writes "ValueError: <message>" here, and the database instrumentation the
        # whole server message, whose detail line contains row values. Keep only a type name.
        kind = (status.description or "").split(":", 1)[0]
        status = Status(StatusCode.ERROR, kind if _TYPE_NAME.fullmatch(kind) else None)
    return ReadableSpan(
        name=span.name[:_MAX_ATTRIBUTE],
        context=span.get_span_context(),
        parent=span.parent,
        resource=span.resource,
        attributes=_attributes(span.attributes),
        events=[_event(event) for event in span.events],
        links=span.links,
        kind=span.kind,
        status=status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )
