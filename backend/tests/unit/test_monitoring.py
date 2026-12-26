"""What the gauges read: dependencies that hang, the backup status file, the worker's activity,
and calls to model providers."""

import json
import threading
from collections.abc import Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import httpx2
import pytest
from opentelemetry.sdk.trace import TracerProvider
from sqlalchemy import create_engine

from app.core import metrics
from app.core.config import Settings
from app.domain.ai.models import ModelTask
from app.domain.extraction.schema import PaperExtraction
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.llm.anthropic_chat import AnthropicChat
from app.infrastructure.llm.metering import MeteredChat, count_retry, measured_call
from app.infrastructure.observability.backup import read_backup_status
from app.infrastructure.postgres.monitoring import PostgresMonitor, QueueCount
from app.monitoring import (
    PROJECTED_EVENTS,
    declare_labels,
    report_command,
    watch_backup,
    watch_dependencies,
    watch_pool,
    watch_queues,
)
from app.worker import Activity, _named
from tests.conftest import StubProbe
from tests.support.budget import ample
from tests.support.claude import fake_client, fake_message
from tests.support.telemetry import Telemetry, captured

MARKER = "zq-marker-7f3a"


@pytest.fixture
def telemetry(monkeypatch: pytest.MonkeyPatch) -> Iterator[Telemetry]:
    monkeypatch.setattr(metrics.recorder, "_readers", {})
    monkeypatch.setattr(metrics.recorder, "_allowed", {})
    with captured(TracerProvider()) as collected:
        yield collected


# -------------------------------------------------------------------------------- dependencies
class _Hanging:
    name = "object_storage"

    def __init__(self) -> None:
        self.released = threading.Event()

    def check(self) -> bool:
        return self.released.wait(30)


def test_a_dependency_that_hangs_is_reported_as_not_ready(telemetry: Telemetry) -> None:
    hanging = _Hanging()
    watch_dependencies([hanging, StubProbe("database", True)])

    assert telemetry.values(metrics.DEPENDENCY_READY, dependency="object_storage") == [0]
    assert telemetry.values(metrics.DEPENDENCY_READY, dependency="database") == [1]
    hanging.released.set()


def test_each_dependency_reports_its_own_state(telemetry: Telemetry) -> None:
    watch_dependencies([StubProbe("database", True), StubProbe("search_index", False)])

    assert telemetry.values(metrics.DEPENDENCY_READY, dependency="database") == [1]
    assert telemetry.values(metrics.DEPENDENCY_READY, dependency="search_index") == [0]


def test_the_connection_pool_reports_its_use_and_its_limit(telemetry: Telemetry) -> None:
    engine = create_engine("postgresql+psycopg://nobody@127.0.0.1:1/none", pool_size=3)
    watch_pool(engine)

    assert telemetry.values(metrics.POOL_LIMIT) == [13]
    assert telemetry.values(metrics.POOL_CONNECTIONS, state="in_use") == [0]


# -------------------------------------------------------------------------------------- queues
class _Queues(PostgresMonitor):
    """The queues as a test sets them."""

    def __init__(self, *counts: QueueCount) -> None:
        self.counts = counts

    def queues(self) -> list[QueueCount]:
        return list(self.counts)


def test_events_without_a_subscriber_are_reported_together(telemetry: Telemetry) -> None:
    watch_queues(
        _Queues(
            QueueCount("outbox_events", MARKER, waiting=2, failing=0, oldest_seconds=40),
            QueueCount("outbox_events", "paper.registered", 1, failing=1, oldest_seconds=70),
        )
    )

    assert telemetry.values(metrics.EVENTS, event_type=metrics.OTHER, state="waiting") == [2]
    assert telemetry.values(metrics.EVENTS, event_type=metrics.OTHER, state="failing") == [1]
    assert telemetry.values(metrics.EVENT_AGE, event_type=metrics.OTHER) == [70]
    assert MARKER not in telemetry.everything()


def test_events_that_were_given_up_are_not_part_of_the_backlog(telemetry: Telemetry) -> None:
    watch_queues(
        _Queues(QueueCount("outbox_events_given_up", MARKER, 3, failing=3, oldest_seconds=9000))
    )

    assert telemetry.values(metrics.EVENTS, event_type=metrics.OTHER, state="given_up") == [3]
    assert telemetry.values(metrics.EVENTS, event_type=metrics.OTHER, state="failing") == [0]
    assert telemetry.values(metrics.EVENT_AGE, event_type=metrics.OTHER) == [0]


def test_an_empty_queue_is_reported_as_zero_for_every_type_of_event(
    settings: Settings, telemetry: Telemetry
) -> None:
    """The collector repeats the last value of a series that stops, and so would the alert."""
    declare_labels(settings)
    watch_queues(_Queues())

    for event_type in (*PROJECTED_EVENTS, metrics.OTHER):
        assert telemetry.values(metrics.EVENT_AGE, event_type=event_type) == [0]
        for state in ("waiting", "failing", "given_up"):
            assert telemetry.values(metrics.EVENTS, event_type=event_type, state=state) == [0]


# -------------------------------------------------------------------------------------- backup
def _status(path: Path, **changes: Any) -> Path:
    content = {"last_success_at": "2026-12-24T02:00:00Z", "set_id": MARKER, "verified": True}
    path.write_text(json.dumps({**content, **changes}), encoding="utf-8")
    return path


def test_the_age_of_the_last_backup_comes_from_its_status_file(
    tmp_path: Path, telemetry: Telemetry
) -> None:
    watch_backup(_status(tmp_path / "status.json"))

    assert telemetry.values(metrics.BACKUP_TIME) == [1798077600]
    assert telemetry.values(metrics.BACKUP_VERIFIED) == [1]
    assert telemetry.values(metrics.BACKUP_READABLE) == [1]
    assert MARKER not in telemetry.everything()


@pytest.mark.parametrize(
    "changes",
    [
        {"last_success_at": None},
        {"last_success_at": "yesterday"},
        {"last_success_at": "2026-12-24T02:00:00"},  # no time zone: hours off, perhaps
        {"verified": "yes"},
    ],
)
def test_a_status_file_that_breaks_the_contract_counts_as_unreadable(
    changes: dict[str, Any], tmp_path: Path, telemetry: Telemetry
) -> None:
    watch_backup(_status(tmp_path / "status.json", **changes))

    assert telemetry.values(metrics.BACKUP_READABLE) == [0]
    assert telemetry.values(metrics.BACKUP_TIME) == []


def test_a_missing_or_oversized_status_file_is_unreadable(tmp_path: Path) -> None:
    assert read_backup_status(tmp_path / "missing.json") is None
    assert read_backup_status(_status(tmp_path / "big.json", set_id="x" * 100_000)) is None


# -------------------------------------------------------------------------------------- worker
def test_a_worker_reports_progress_and_its_busy_time() -> None:
    now = [100.0]
    activity = Activity(clock=lambda: now[0], wall_clock=lambda: 1_000 + now[0])

    with activity.work():
        now[0] += 30
        # Halfway through a long job the time already counts, and the heartbeat is its start.
        assert activity.busy_seconds() == 30
        assert activity.heartbeat() == 1_100
        now[0] += 10
    assert (activity.busy_seconds(), activity.heartbeat()) == (40, 1_140)

    now[0] += 60
    activity.progress()
    assert (activity.busy_seconds(), activity.heartbeat()) == (40, 1_200)


def test_the_worker_does_not_report_under_the_name_of_the_api() -> None:
    assert _named(Settings(_env_file=None)).service_name == "research-ingestion-worker"
    chosen = Settings(_env_file=None, OTEL_SERVICE_NAME="night-shift")
    assert _named(chosen).service_name == "night-shift"


# --------------------------------------------------------------------------------- model calls
def _structured(chat: MeteredChat) -> None:
    chat.structured(
        MARKER, MARKER, PaperExtraction, max_output_tokens=100, effort="low", budget=ample()
    )


def test_a_model_call_is_measured_with_its_tokens_and_cost(telemetry: Telemetry) -> None:
    declare_labels(Settings(_env_file=None))
    extraction = PaperExtraction(
        title=MARKER, research_questions=[], claims=[], entities=[], results=[]
    )
    client = fake_client([fake_message(extraction)])
    _structured(MeteredChat(AnthropicChat(client, "claude-opus-5-5"), ModelTask.EXTRACTION))

    call = {"provider": "anthropic", "model": "claude-opus-5-5", "task": "extraction"}
    assert telemetry.values(metrics.MODEL_SECONDS, outcome="ok", **call) == [1]
    assert telemetry.values(metrics.MODEL_TOKENS, direction="input", **call) == [1000]
    assert telemetry.values(metrics.MODEL_TOKENS, direction="output", **call) == [500]
    [cost] = telemetry.values(metrics.MODEL_COST, **call)
    assert cost > 0
    assert MARKER not in telemetry.everything()


def test_a_model_name_somebody_typed_is_not_a_label(telemetry: Telemetry) -> None:
    declare_labels(Settings(_env_file=None))
    with measured_call("groq", MARKER, "extraction"):
        pass

    [(labels, _)] = telemetry.points(metrics.MODEL_SECONDS)
    assert labels["model"] == metrics.OTHER


@pytest.mark.parametrize(
    ("error", "outcome"),
    [
        (IngestionFailure(FailureClass.TIMEOUT, MARKER), "timeout"),
        (IngestionFailure(FailureClass.BUDGET_EXCEEDED, MARKER), "budget_exceeded"),
        (IngestionFailure(FailureClass.PROVIDER_ERROR, MARKER), "provider_error"),
        (RuntimeError(MARKER), "provider_error"),
    ],
)
def test_a_failed_model_call_is_counted_by_what_went_wrong(
    error: Exception, outcome: str, telemetry: Telemetry
) -> None:
    with pytest.raises(type(error)), measured_call("anthropic", "x", "extraction"):
        raise error

    assert telemetry.values(metrics.MODEL_SECONDS, outcome=outcome) == [1]
    assert MARKER not in telemetry.everything()


def test_a_request_that_a_provider_client_sends_again_is_counted(telemetry: Telemetry) -> None:
    """With the real client library, so that a change of its retry header is noticed."""
    import anthropic

    answers = iter([httpx2.Response(500), httpx2.Response(400, json={"error": {"message": "x"}})])
    client = anthropic.Anthropic(
        api_key="test-key",  # gitleaks:allow
        max_retries=1,
        http_client=anthropic.DefaultHttpxClient(
            transport=httpx2.MockTransport(lambda _: next(answers)),
            event_hooks={"request": [count_retry]},
        ),
    )
    with (
        pytest.raises(anthropic.BadRequestError),
        measured_call("anthropic", "claude-opus-5-5", "extraction"),
    ):
        client.messages.create(
            model="claude-opus-5-5",
            max_tokens=1,
            messages=[{"role": "user", "content": MARKER}],
        )

    assert telemetry.values(metrics.MODEL_RETRIES, provider="anthropic", task="extraction") == [1]
    assert MARKER not in telemetry.everything()


def test_a_retry_outside_a_measured_call_is_ignored() -> None:
    count_retry(SimpleNamespace(headers={"x-stainless-retry-count": "1"}))


# ------------------------------------------------------------------------------------ commands
def test_the_graph_check_and_the_evaluations_report_what_they_found(telemetry: Telemetry) -> None:
    settings = Settings(_env_file=None)
    report_command(settings, "check-graph", {"problems": [MARKER, MARKER]})
    report_command(
        settings,
        "evaluate-retrieval",
        {"metrics": {"B": {"recall@10": {"mean": 0.8, "n": 5}, "mrr": None}}},
    )
    assert telemetry.values(metrics.GRAPH_PROBLEMS) == [2]
    retrieval = {"suite": "retrieval-baselines", "configuration": "B"}
    assert telemetry.values(metrics.EVALUATION_SCORE, measure="recall@10", **retrieval) == [0.8]
    assert telemetry.values(metrics.EVALUATION_SCORE, measure="mrr", **retrieval) == []

    report_command(
        settings,
        "evaluate-conflicts",
        {
            "suite": "conflict-detection",
            "metrics": {"conflict_precision": {"estimate": {"mean": 0.9}, "meets_target": True}},
        },
    )
    assert telemetry.values(metrics.EVALUATION_SCORE, measure="conflict_precision") == [0.9]
    assert MARKER not in telemetry.everything()


def test_a_command_without_findings_sends_nothing(telemetry: Telemetry) -> None:
    report_command(Settings(_env_file=None), "rebuild-graph", {"problems": [MARKER]})

    assert telemetry.values(metrics.GRAPH_PROBLEMS) == []
