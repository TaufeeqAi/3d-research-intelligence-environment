"""Metrics have closed label sets (ADR-015): nothing a caller, a document or an administrator
wrote can become a label value, and no metric grows a series for each tenant or paper."""

import re
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import TracerProvider

from app.core import metrics
from app.core.metrics import (
    CATALOGUE,
    OTHER,
    Background,
    Kind,
    Reading,
    ReadingOverdueError,
    Recorder,
    count_refused,
)
from app.domain.common.errors import PermissionDeniedError
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.monitoring import PROJECTED_EVENTS
from app.worker import graph_handlers
from tests.support.telemetry import Telemetry, captured

MARKER = "zq-marker-7f3a"
# What must never be a label: each has a value per customer, person, document or request.
_IDENTIFYING = re.compile(
    r"tenant|workspace|project|user|paper|run|job_id|event_id|request|trace|question|url|address"
)


@pytest.fixture
def measurements() -> Recorder:
    return Recorder()


@pytest.fixture
def telemetry(measurements: Recorder) -> Iterator[Telemetry]:
    with captured(TracerProvider(), measurements=measurements) as collected:
        yield collected


@pytest.fixture
def process_telemetry(app: FastAPI, monkeypatch: pytest.MonkeyPatch) -> Iterator[Telemetry]:
    """What the API records through the process-wide recorder."""
    # The gauges of the application read a database, which unit tests do not have.
    monkeypatch.setattr(metrics.recorder, "_readers", {})
    with captured(TracerProvider()) as collected:
        yield collected


# ----------------------------------------------------------------------------------- catalogue
def test_no_label_identifies_a_customer_a_person_a_document_or_a_request() -> None:
    names = {label.name for metric in CATALOGUE.values() for label in metric.labels}
    assert [name for name in names if _IDENTIFYING.search(name)] == []


def test_every_label_has_a_small_closed_set_of_values() -> None:
    for metric in CATALOGUE.values():
        for label in metric.labels:
            if label.values is None:
                assert label in (metrics.ROUTE, metrics.EVENT_TYPE, metrics.MODEL)
            else:
                assert OTHER in label.values
                assert len(label.values) <= 25, (metric.name, label.name)


def test_names_say_what_they_measure_and_in_which_unit() -> None:
    for name, metric in CATALOGUE.items():
        assert re.fullmatch(r"research_[a-z_]+", name)
        assert name.endswith("_total") == (metric.kind in (Kind.COUNTER, Kind.WATCHED_COUNTER))
        assert (metric.buckets is not None) == (metric.kind is Kind.HISTOGRAM)
        if metric.kind is Kind.HISTOGRAM:
            assert name.endswith("_seconds")


def test_the_counted_events_are_those_the_projections_subscribe_to() -> None:
    class _Projection:
        def __getattr__(self, name: str) -> object:
            return lambda event: None

    projection = _Projection()
    handlers = graph_handlers(lambda event: None, projection, projection)  # type: ignore[arg-type]
    assert set(handlers) == PROJECTED_EVENTS


# ------------------------------------------------------------------------------------ recorder
def test_a_value_outside_its_set_is_recorded_as_other(measurements: Recorder) -> None:
    labels = measurements.bounded(
        metrics.MODEL_SECONDS,
        {"provider": MARKER, "model": MARKER, "task": "extraction", "outcome": "ok"},
    )
    assert labels == {"provider": OTHER, "model": OTHER, "task": "extraction", "outcome": "ok"}


def test_a_label_the_metric_does_not_have_is_a_mistake(measurements: Recorder) -> None:
    with pytest.raises(ValueError, match="has no label"):
        measurements.add(metrics.HTTP_REFUSED, reason="rate_limit", tenant="1")


def test_only_open_labels_can_be_given_values(measurements: Recorder) -> None:
    measurements.allow(metrics.MODEL, ["claude-opus-5-5"])
    labels = {"provider": "anthropic", "task": "extraction", "direction": "input"}

    known = measurements.bounded(metrics.MODEL_TOKENS, {**labels, "model": "claude-opus-5-5"})
    assert known["model"] == "claude-opus-5-5"
    with pytest.raises(ValueError, match="fixed"):
        measurements.allow(metrics.PROVIDER, [MARKER])


def test_readings_of_unknown_values_are_added_up(
    telemetry: Telemetry, measurements: Recorder
) -> None:
    measurements.allow(metrics.EVENT_TYPE, ["paper_version.ingested"])
    measurements.watch(
        metrics.EVENTS,
        lambda: [
            Reading(2, {"event_type": f"{MARKER}.a", "state": "waiting"}),
            Reading(3, {"event_type": f"{MARKER}.b", "state": "waiting"}),
            Reading(1, {"event_type": "paper_version.ingested", "state": "waiting"}),
        ],
    )

    assert telemetry.values(metrics.EVENTS, event_type=OTHER) == [5]
    assert telemetry.values(metrics.EVENTS, event_type="paper_version.ingested") == [1]


def test_a_reading_that_fails_leaves_out_its_own_metric_only(
    telemetry: Telemetry, measurements: Recorder
) -> None:
    def broken() -> list[Reading]:
        raise ConnectionError(MARKER)

    measurements.watch(metrics.JOB_WAIT, broken)
    measurements.watch(metrics.POOL_LIMIT, lambda: [Reading(15)])

    assert telemetry.values(metrics.POOL_LIMIT) == [15]
    assert telemetry.values(metrics.JOB_WAIT) == []
    # Said once, not at every export.
    [record] = telemetry.records_of("app.core.metrics")
    assert (record["event"], record["metric"]) == ("metrics.reading_failed", metrics.JOB_WAIT.name)
    assert MARKER not in telemetry.everything()


def test_metrics_exported_together_share_one_reading() -> None:
    now = [0.0]
    readings = iter(range(10))
    read = Background(lambda: next(readings), every=5, clock=lambda: now[0])

    assert (read(), read()) == (0, 0)
    now[0] = 5.0
    assert read() == 1


def test_a_server_that_hangs_does_not_hold_up_the_export() -> None:
    now = [0.0]
    answers = threading.Event()
    asked = []

    def hang() -> str:
        asked.append(1)
        answers.wait(30)
        return "answered"

    read = Background(hang, every=5, clock=lambda: now[0])
    started = time.monotonic()
    for _ in range(4):
        with pytest.raises(ReadingOverdueError):
            read()
        now[0] += 5
    # One question waits for its answer; exports neither wait with it nor ask again.
    assert time.monotonic() - started < 4 * Background.PATIENCE_SECONDS
    assert len(asked) == 1

    answers.set()
    time.sleep(0.2)
    assert read() == "answered"


def test_a_value_is_not_repeated_long_after_the_server_went_silent() -> None:
    now = [0.0]
    silent = threading.Event()
    replies: Iterator[Callable[[], object]] = iter([lambda: 1, lambda: silent.wait(30)])
    read = Background(lambda: next(replies)(), every=5, clock=lambda: now[0])

    assert read() == 1
    now[0] = 10.0
    assert read() == 1  # late, but recent enough
    now[0] = 6 + Background.GRACE_SECONDS
    with pytest.raises(ReadingOverdueError):
        read()
    silent.set()


def test_a_counter_that_should_stay_at_zero_starts_there(telemetry: Telemetry) -> None:
    # Without a zero before it, the first violation is no increase and no alert fires.
    for boundary in ("row_level_security", "object_storage"):
        assert telemetry.values(metrics.BOUNDARY_VIOLATIONS, boundary=boundary) == [0]


def test_reaching_for_another_tenants_file_is_refused_counted_and_logged(
    process_telemetry: Telemetry, tmp_path: Path
) -> None:
    files = FilesystemBlobStore(tmp_path)
    mine, theirs = uuid4(), uuid4()
    TenantScopedStore(files, theirs).put(f"tenants/{theirs}/paper", b"theirs", "application/pdf")

    with pytest.raises(PermissionDeniedError):
        TenantScopedStore(files, mine).get(f"tenants/{theirs}/paper")

    violations = process_telemetry.values(metrics.BOUNDARY_VIOLATIONS, boundary="object_storage")
    assert violations == [1]
    [line] = [r for r in process_telemetry.log_records if r["event"] == "tenant_boundary.refused"]
    assert line["reason"] == "object_storage"


def test_refused_requests_are_counted_by_reason(process_telemetry: Telemetry) -> None:
    count_refused("rate_limit")
    count_refused(MARKER)

    assert process_telemetry.values(metrics.HTTP_REFUSED, reason="rate_limit") == [1]
    assert process_telemetry.values(metrics.HTTP_REFUSED, reason=OTHER) == [1]


# ----------------------------------------------------------------------------------------- API
def test_requests_are_counted_by_route_template(app: FastAPI, process_telemetry: Telemetry) -> None:
    workspace, paper = uuid4(), uuid4()
    with TestClient(app) as client:
        client.get("/api/v1/server")
        client.get(f"/api/v1/workspaces/{workspace}/papers/{paper}?q={MARKER}")
        client.get(f"/api/v1/{MARKER}")
        client.request(MARKER.upper(), "/api/v1/server")

    labels = [found for found, _ in process_telemetry.points(metrics.HTTP_SECONDS)]
    routes = {found["route"] for found in labels}
    assert "/api/v1/workspaces/{workspace_id}/papers/{paper_id}" in routes
    assert metrics.UNMATCHED_ROUTE in routes
    assert {found["method"] for found in labels} == {"GET", OTHER}
    written = process_telemetry.everything()
    assert MARKER not in written.lower()


def test_the_log_line_of_a_request_names_its_identifiers_and_nothing_else(
    app: FastAPI, process_telemetry: Telemetry
) -> None:
    workspace = uuid4()
    with TestClient(app) as client:
        client.get(f"/api/v1/workspaces/{workspace}/papers/{MARKER}?title={MARKER}")

    [line] = process_telemetry.records_of("app.request")
    assert line["path"] == f"/api/v1/workspaces/{workspace}/papers/{{paper_id}}"
    assert line["route"] == "/api/v1/workspaces/{workspace_id}/papers/{paper_id}"
    assert line["trace_id"]
