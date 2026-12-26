"""Nothing that a person or a document wrote leaves the process as telemetry (SEC-OB-1).

Every test puts a marker where content has been seen to escape: arguments of log calls,
messages of exceptions, SQL, attributes that libraries set on spans.
"""

import json
import logging
from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest
import structlog
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.trace import SpanKind, Status, StatusCode
from sqlalchemy.exc import IntegrityError

from app.core.config import Settings
from app.core.logging import configure_logging, get_logger
from app.core.redaction import WITHHELD, describe_exception, safe_traceback, scrub_sql
from tests.support.telemetry import Telemetry, captured

MARKER = "zq-marker-7f3a confidential sentence"


@pytest.fixture
def provider() -> TracerProvider:
    return TracerProvider()


@pytest.fixture
def telemetry(provider: TracerProvider) -> Iterator[Telemetry]:
    with captured(provider) as collected:
        yield collected


class _ServerError(Exception):
    """What psycopg raises: the message has the row values in its detail line."""

    sqlstate = "23505"
    diag = SimpleNamespace(constraint_name="uq_papers_title")


# --------------------------------------------------------------------------------------- logs
def test_a_field_nobody_reviewed_is_withheld_and_named(telemetry: Telemetry) -> None:
    get_logger("app.test").info("test.event", question=MARKER, job_id="1")

    [record] = telemetry.records_of("app.test")
    assert record["withheld"] == ["question"]
    assert record["job_id"] == "1"
    assert MARKER not in telemetry.everything()


def test_an_exception_is_logged_with_its_place_and_without_its_message(
    telemetry: Telemetry,
) -> None:
    def broken() -> None:
        try:
            raise ValueError(MARKER)
        except ValueError as error:
            raise RuntimeError(f"while reading {MARKER}") from error

    for logger in (get_logger("app.test"), logging.getLogger("app.test")):
        try:
            broken()
        except RuntimeError:
            logger.exception("test.failed")

    assert MARKER not in telemetry.everything()
    for record in telemetry.records_of("app.test"):
        assert record["error_type"] == "RuntimeError"
        assert "caused by ValueError" in record["exception"]
        assert "in broken" in record["exception"]


def test_a_group_of_exceptions_is_described_member_by_member() -> None:
    group = ExceptionGroup(MARKER, [ValueError(MARKER), KeyError(MARKER)])

    text = safe_traceback(group)

    assert MARKER not in text
    assert "ValueError" in text
    assert "KeyError" in text


def test_a_database_error_keeps_its_codes_and_loses_its_row_values() -> None:
    error = IntegrityError("INSERT INTO papers", {"title": MARKER}, _ServerError(MARKER))

    assert describe_exception(error) == (
        "IntegrityError (sqlstate=23505, constraint=uq_papers_title)"
    )


def test_a_library_message_keeps_its_template_only(telemetry: Telemetry) -> None:
    library = logging.getLogger("some_sdk.client")
    library.warning("request options: %s after %d ms", {"messages": MARKER}, 12)
    library.warning(f"prompt was {MARKER}")

    first, second = telemetry.records_of("some_sdk.client")
    assert first["event"] == f"request options: {WITHHELD} after {WITHHELD} ms"
    assert second["event"] == WITHHELD
    assert MARKER not in telemetry.everything()


def test_an_application_message_with_named_values_becomes_checked_fields(
    telemetry: Telemetry,
) -> None:
    logger = logging.getLogger("app.application.ingestion.pipeline")
    logger.warning("ingestion.stage_failed job_id=%s stage=%s", "42", "PARSING")
    logger.warning("ingestion.other title=%s", MARKER)

    known, unknown = telemetry.records_of(logger.name)
    assert (known["event"], known["job_id"], known["stage"]) == (
        "ingestion.stage_failed",
        "42",
        "PARSING",
    )
    assert unknown["withheld"] == ["title"]
    assert MARKER not in telemetry.everything()


def test_what_an_unverified_token_claims_is_logged_only_when_it_is_a_code(
    telemetry: Telemetry,
) -> None:
    get_logger("app.test").info("auth.token_refused", kid=MARKER, algorithm="none")

    [record] = telemetry.records_of("app.test")
    assert (record["kid"], record["algorithm"]) == (WITHHELD, "none")


def test_both_ways_out_carry_the_same_redacted_record(telemetry: Telemetry) -> None:
    get_logger("app.test").info("test.event", question=MARKER)

    [line] = telemetry.records_of("app.test")
    assert line in [json.loads(exported) for exported in telemetry.exported_logs]


@pytest.mark.parametrize("log_format", ["json", "console"])
def test_standard_output_is_redacted_in_every_format(
    log_format: Any, capsys: pytest.CaptureFixture[str]
) -> None:
    configure_logging(Settings(_env_file=None, log_format=log_format))
    try:
        try:
            raise ValueError(MARKER)
        except ValueError:
            get_logger("app.test").exception("test.failed", question=MARKER)
        logging.getLogger("some_sdk").warning("body: %s", MARKER)
    finally:
        structlog.reset_defaults()

    written = capsys.readouterr().out
    assert "test.failed" in written
    assert "zq-marker" not in written


@pytest.mark.parametrize(
    "library",
    [
        "httpx",
        "httpx2",
        "httpcore",
        "openai",
        "anthropic",
        "botocore",
        "boto3",
        "sqlalchemy.engine",
    ],
)
def test_the_debug_level_of_the_application_does_not_open_up_libraries(library: str) -> None:
    configure_logging(Settings(_env_file=None, log_level="DEBUG"))

    assert logging.getLogger("app.worker").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger(library).isEnabledFor(logging.INFO)


# -------------------------------------------------------------------------------------- spans
def test_a_span_keeps_reviewed_attributes_only(
    provider: TracerProvider, telemetry: Telemetry
) -> None:
    with provider.get_tracer("test").start_as_current_span(
        "GET /search",
        attributes={
            "http.route": "/search",
            "http.url": f"http://api/search?q={MARKER}",
            "http.target": f"/search?q={MARKER}",
            "http.user_agent": "somebody's browser",
            "net.peer.ip": "203.0.113.7",
            "research.question": MARKER,
        },
    ):
        pass

    [span] = telemetry.spans
    assert dict(span.attributes or {}) == {"http.route": "/search"}


def test_an_exception_on_a_span_keeps_its_type_only(
    provider: TracerProvider, telemetry: Telemetry
) -> None:
    with (
        pytest.raises(ValueError, match="zq-marker"),
        provider.get_tracer("test").start_as_current_span("work"),
    ):
        raise ValueError(MARKER)

    [span] = telemetry.spans
    assert span.status.status_code is StatusCode.ERROR
    assert span.status.description == "ValueError"
    [event] = span.events
    assert dict(event.attributes or {}) == {"exception.type": "ValueError"}


def test_a_status_text_that_is_a_server_message_is_dropped(
    provider: TracerProvider, telemetry: Telemetry
) -> None:
    # What the database instrumentation does with a failed statement.
    span = provider.get_tracer("test").start_span("INSERT", kind=SpanKind.CLIENT)
    span.set_status(Status(StatusCode.ERROR, f"duplicate key\nDETAIL: Key (title)=({MARKER})"))
    span.end()

    [exported] = telemetry.spans
    assert exported.status.description is None


def test_literals_are_removed_from_sql() -> None:
    assert scrub_sql("SELECT 1 WHERE title = 'it''s here' AND n = %(n)s") == (
        "SELECT 1 WHERE title = '?' AND n = %(n)s"
    )
