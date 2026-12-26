"""Telemetry end to end: what is measured, that one trace follows a paper from its upload to the
search index, and that nothing anybody wrote gets into it (SEC-OB-1, SEC-OB-2).

A marker is put wherever content enters the system: the text, title and file name of a paper, a
search, a question, a hypothesis, the name of a workspace's user, a provider key, a provider's
replies and its error messages, and a database error. A real HTTP client talks to a stand-in
provider on this machine, and every logger is opened to DEBUG, because libraries say most there.
Then everything the process would have sent anywhere is searched for the marker.
"""

import json
import os
import threading
import time
from base64 import b64encode
from collections.abc import Callable, Iterator, Sequence
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from opentelemetry.sdk.trace import ReadableSpan
from opentelemetry.trace import SpanKind
from sqlalchemy import Engine, text

from app.application.ports import OutboxMessage
from app.application.retrieval.indexing import INGESTED_EVENT
from app.composition import ingestion_pipeline, model_stack
from app.core import metrics
from app.core.config import Settings
from app.core.telemetry import configure_tracing
from app.domain.common.errors import PermissionDeniedError
from app.domain.vocabulary import IngestionState
from app.infrastructure.postgres.monitoring import PostgresMonitor
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import (
    PostgresActivityLog,
    PostgresUnitOfWorkFactory,
)
from app.main import create_app
from app.worker import EventHandler, Worker, graph_handlers
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab, as_tenant
from tests.support.limits import OUT_OF_THE_WAY
from tests.support.pdf import article
from tests.support.telemetry import Telemetry, captured

# Letters only, so that no tokenizer takes it apart, and nothing else contains it.
MARKER = "zqmarkerword"
UPLOAD = "POST /api/v1/workspaces/{workspace_id}/uploads"


# ----------------------------------------------------------------------------- stand-in provider
class Provider(ThreadingHTTPServer):
    """An OpenAI-compatible service that repeats what it was sent, as real ones do in errors."""

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _ProviderRequest)
        self.answer: Callable[[str], tuple[int, dict[str, Any]]] = refuse
        self.received: list[str] = []

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/v1"


class _ProviderRequest(BaseHTTPRequestHandler):
    server: Provider

    def do_GET(self) -> None:
        self._reply(200, {"object": "list", "data": [{"id": "stand-in", "object": "model"}]})

    def do_POST(self) -> None:
        body = self.rfile.read(int(self.headers["content-length"])).decode()
        self.server.received.append(body)
        self._reply(*self.server.answer(body))

    def _reply(self, status: int, content: dict[str, Any]) -> None:
        data = json.dumps(content).encode()
        self.send_response(status)
        self.send_header("content-type", "application/json")
        self.send_header("content-length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, format: str, *args: Any) -> None:
        return None


def refuse(body: str) -> tuple[int, dict[str, Any]]:
    return 400, {"error": {"message": f"your prompt {MARKER} {body[:2000]} is not allowed"}}


def break_down(body: str) -> tuple[int, dict[str, Any]]:
    return 500, {"error": {"message": f"crashed on {MARKER}"}}


def ramble(body: str) -> tuple[int, dict[str, Any]]:
    message = {"role": "assistant", "content": f"{MARKER} is not what you asked for"}
    return 200, {
        "id": "x",
        "object": "chat.completion",
        "created": 0,
        "model": "stand-in",
        "choices": [{"index": 0, "finish_reason": "stop", "message": message}],
        "usage": {"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
    }


@pytest.fixture(scope="module")
def provider() -> Iterator[Provider]:
    server = Provider()
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server
    server.shutdown()


# ------------------------------------------------------------------------------------ deployment
class Deployment:
    """An API and a worker that share their index, watched by one collector."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.app = create_app(settings)

    def worker(self, handlers: dict[str, EventHandler] | None = None) -> Worker:
        state = self.app.state
        engine = state.database.engine
        units_of_work = PostgresUnitOfWorkFactory(engine)
        models = model_stack(self.settings, units_of_work).models
        return Worker(
            PostgresWorkQueue(engine),
            ingestion_pipeline(self.settings, units_of_work, models=models),
            worker_id="test-worker",
            lease_seconds=300,
            poll_seconds=0.01,
            handlers=handlers
            or graph_handlers(
                state.indexing.handle_ingested, state.graph_projector, state.graphrag_indexer
            ),
        )


@pytest.fixture(scope="module")
def deployment(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Deployment:
    assert test_database.app_database_url is not None
    return Deployment(
        Settings(
            _env_file=None,
            environment="test",
            database_url=test_database.app_database_url,
            storage_path=str(object_root),
            vector_backend="memory",
            credentials_key=b64encode(os.urandom(32)).decode(),
            worker_max_attempts=1,
            **OUT_OF_THE_WAY,
        )
    )


@pytest.fixture(scope="module")
def http(deployment: Deployment) -> Iterator[TestClient]:
    with TestClient(deployment.app, raise_server_exceptions=False) as client:
        yield client


@pytest.fixture
def telemetry(deployment: Deployment) -> Iterator[Telemetry]:
    with captured(configure_tracing(deployment.settings)) as collected:
        yield collected


def paper(title: str) -> bytes:
    """A paper with the marker in every part of it. Each call makes a different document."""
    serial = uuid4().hex
    return article(
        f"{title} {MARKER} {serial}",
        [f"Ada {MARKER.title()}"],
        f"We present WorldSim, a video prediction model for {MARKER}.",
        [("Experiments", f"WorldSim achieves an FVD of 94.1 on {MARKER} videos in {serial}.")],
        [f"[1] B. {MARKER.title()}. Benchmarks of {MARKER}. 2024."],
    )


def upload(http: TestClient, lab: Lab, data: bytes) -> dict[str, Any]:
    response = http.post(
        f"/api/v1{lab.base}/uploads",
        files={"file": (f"{MARKER}.pdf", data, "application/pdf")},
        data={"origin_url": f"https://example.org/{MARKER}?token={MARKER}"},
        headers={"X-Dev-Subject": f"{lab.slug}-researcher"},
    )
    assert response.status_code == 201, response.text
    return response.json()  # type: ignore[no-any-return]


def processed(deployment: Deployment, lab: Lab, uploaded: dict[str, Any]) -> str:
    """Run the worker until the job has ended, and return how. A job waits between looks at the
    search index, so the queue can be empty before it is done."""
    deadline = time.monotonic() + 120
    while True:
        deployment.worker().run(drain=True)
        job = lab.viewer.get(f"{lab.base}/ingestion-jobs/{uploaded['job']['id']}")
        if job["state"] in ("COMPLETED", "FAILED") or time.monotonic() > deadline:
            return str(job["state"])
        time.sleep(0.5)


# --------------------------------------------------------------------------------- what leaks
def test_nothing_anybody_wrote_is_in_any_telemetry(
    http: TestClient,
    deployment: Deployment,
    provider: Provider,
    owner_engine: Engine,
    telemetry: Telemetry,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lab = _lab(http, owner_engine, f"{MARKER}-lab")

    # Upload and extraction, search and answers without a model.
    uploaded = upload(http, lab, paper("WorldSim"))
    assert processed(deployment, lab, uploaded) == "COMPLETED"
    project = lab.researcher.post(f"{lab.base}/projects", {"name": MARKER})
    base = f"{lab.base}/projects/{project['id']}"
    lab.researcher.put(f"{base}/papers/{uploaded['paper_id']}")
    question = f"What FVD does WorldSim reach on {MARKER}?"
    found = lab.viewer.post(f"{base}/search", {"query": question}, 200)
    assert MARKER in json.dumps(found).lower()  # it is there to be leaked
    lab.researcher.post(f"{base}/research-runs", {"question": question})
    with http.stream(
        "POST",
        f"/api/v1{base}/research-runs/stream",
        json={"question": question},
        headers={"X-Dev-Subject": f"{lab.slug}-researcher"},
    ) as stream:
        assert "event: completed" in stream.read().decode()

    # Gaps and hypotheses.
    lab.researcher.post(f"{base}/gap-analyses", {})
    lab.researcher.post(f"{base}/hypotheses", {"statement": f"{MARKER} lowers the FVD."})

    # A provider that refuses, breaks down and answers something else, for answers and papers.
    credential = lab.admin.post(
        f"/organizations/{lab.organization_id}/ai/credentials",
        {
            "provider": "openai_compatible",
            "label": MARKER,
            "base_url": provider.url,
            "api_key": f"sk-{MARKER}-{MARKER}",
        },
    )["credential"]
    for task in ("answer_drafting", "extraction"):
        chosen = lab.admin.request(
            "PUT",
            f"/organizations/{lab.organization_id}/ai/tasks/{task}",
            {"kind": "model", "credential_id": credential["id"], "model": "stand-in"},
        )
        assert chosen.status_code == 204, chosen.text
    for answer in (refuse, break_down, ramble):
        provider.answer = answer
        run = lab.researcher.request("POST", f"{base}/research-runs", {"question": question})
        assert run.status_code < 500 or run.status_code == 503, run.text
        failing = upload(http, lab, paper(answer.__name__))
        assert processed(deployment, lab, failing) == "FAILED"
    assert MARKER in "".join(provider.received).lower()

    # A projection that fails with content in its message, and a statement the server refuses,
    # which it does by quoting the value.
    engine = deployment.app.state.database.engine

    def refused_by_the_server(event: OutboxMessage) -> None:
        with engine.begin() as connection:
            connection.execute(text("SELECT CAST(:value AS integer)"), {"value": MARKER})

    def refused_by_the_code(event: OutboxMessage) -> None:
        raise ValueError(f"cannot index {MARKER}")

    lab.researcher.post(f"{lab.base}/papers", {"title": MARKER, "publication_type": "preprint"})
    provider.answer = refuse
    for handler in (refused_by_the_server, refused_by_the_code):
        lab.paper(title=f"{MARKER} {uuid4().hex}")
        deployment.worker({"paper.registered": handler}).run(drain=True)
    with owner_engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        errors = set(connection.execute(text("SELECT last_error FROM outbox_events")).scalars())
    assert MARKER not in str(errors).lower()

    # A request that crashes, one with the marker in every part of its address.
    def crash(*_: Any, **__: Any) -> None:
        raise RuntimeError(f"no such paper: {MARKER}")

    monkeypatch.setattr(deployment.app.state.library, "list_papers", crash)
    assert lab.viewer.request("GET", f"{lab.base}/papers").status_code == 500
    assert lab.viewer.request("GET", f"/{MARKER}/{MARKER}?q={MARKER}").status_code == 404
    http.get("/api/v1/me", headers={"Authorization": f"Bearer {MARKER}", "X-Request-ID": "a b"})

    written = telemetry.everything().lower()
    assert MARKER not in written, _around(written, MARKER)
    # The search would find it: the same records before redaction are full of it.
    assert MARKER in "\n".join(telemetry.before_redaction).lower()
    _assert_everything_was_watched(telemetry)


def _around(written: str, marker: str) -> str:
    place = written.index(marker)
    return written[max(0, place - 400) : place + 100]


def _assert_everything_was_watched(telemetry: Telemetry) -> None:
    """An empty collection contains no marker either."""
    names = {span.name for span in telemetry.spans}
    assert {
        UPLOAD, "ingestion.job", "ingestion.stage", "outbox.deliver", "retrieval",
        "retrieval.path", "answer", "answer.step", "model.call",
    } <= names  # fmt: skip
    events = {record["event"] for record in telemetry.log_records}
    assert {"http.request", "ingestion.stage_failed", "outbox.delivery_failed"} <= events
    assert telemetry.exported_logs
    for metric, labels in (
        (metrics.HTTP_SECONDS, {"status_class": "5xx"}),
        (metrics.STAGE_SECONDS, {"stage": "EXTRACTING", "outcome": "failed"}),
        (metrics.JOB_SECONDS, {"outcome": "completed"}),
        (metrics.DELIVERY_SECONDS, {"event_type": INGESTED_EVENT, "outcome": "delivered"}),
        (metrics.DELIVERY_SECONDS, {"outcome": "failed"}),
        (metrics.RETRIEVAL_SECONDS, {"outcome": "found"}),
        (metrics.RETRIEVAL_PATH_SECONDS, {"path": "text"}),
        (metrics.ANSWER_SECONDS, {"outcome": "failed", "failure_class": "provider_error"}),
        (metrics.FIRST_EVENT_SECONDS, {}),
        (metrics.MODEL_SECONDS, {"provider": "openai_compatible", "outcome": "provider_error"}),
        (metrics.MODEL_SECONDS, {"model": metrics.OTHER, "outcome": "malformed"}),
        (metrics.MODEL_RETRIES, {"provider": "openai_compatible"}),
        (metrics.EVENTS, {"state": "failing"}),
        (metrics.DATABASE_CONNECTIONS, {}),
        (metrics.DEPENDENCY_READY, {"dependency": "database"}),
    ):
        assert sum(telemetry.values(metric, **labels)) > 0, (metric.name, labels)


def test_the_log_line_of_a_request_names_its_tenant_and_no_person(
    http: TestClient, owner_engine: Engine, telemetry: Telemetry
) -> None:
    here, there = _lab(http, owner_engine, "here"), _lab(http, owner_engine, "there")

    assert here.viewer.request("GET", "/me").status_code == 200
    assert there.viewer.request("GET", "/me").status_code == 200
    assert http.get("/api/v1/me").status_code == 401

    lines = [line for line in telemetry.log_records if line["event"] == "http.request"][-3:]
    # The last one is nobody's, and it does not inherit the tenant of the one before.
    expected = [str(here.tenant_id), str(there.tenant_id), None]
    assert [line.get("tenant_id") for line in lines] == expected
    assert not [line for line in lines if "user_id" in line or "withheld" in line]


# -------------------------------------------------------------------------------------- traces
def test_one_trace_follows_a_paper_from_its_upload_to_the_index(
    http: TestClient, deployment: Deployment, owner_engine: Engine, telemetry: Telemetry
) -> None:
    lab = _lab(http, owner_engine, "traced")
    uploaded = upload(http, lab, paper("Traced"))

    assert processed(deployment, lab, uploaded) == "COMPLETED"
    [request] = telemetry.spans_named(UPLOAD)
    [job] = _of_trace(request, telemetry.spans_named("ingestion.job"))[:1]
    stages = _of_trace(request, telemetry.spans_named("ingestion.stage"))
    deliveries = _of_trace(request, telemetry.spans_named("outbox.deliver"))
    assert job.attributes is not None
    assert job.attributes["research.job_id"] == uploaded["job"]["id"]
    seen = [str((stage.attributes or {})["research.stage"]) for stage in stages]
    assert seen[0] == IngestionState.UPLOADED.value
    assert seen[-1] == IngestionState.INDEXING.value
    delivered = {str((span.attributes or {})["research.event_type"]) for span in deliveries}
    assert INGESTED_EVENT in delivered
    # The log lines of the worker carry the same trace.
    trace_id = format(request.context.trace_id, "032x")
    lines = [r for r in telemetry.log_records if r.get("trace_id") == trace_id]
    assert {"http.request"} <= {line["event"] for line in lines}


def test_one_trace_follows_a_question_through_every_step_of_its_answer(
    http: TestClient, deployment: Deployment, owner_engine: Engine, telemetry: Telemetry
) -> None:
    lab = _lab(http, owner_engine, "asking")
    uploaded = upload(http, lab, paper("Asked"))
    assert processed(deployment, lab, uploaded) == "COMPLETED"
    project = lab.researcher.post(f"{lab.base}/projects", {"name": "Asked"})
    base = f"{lab.base}/projects/{project['id']}"
    lab.researcher.put(f"{base}/papers/{uploaded['paper_id']}")

    lab.researcher.post(f"{base}/research-runs", {"question": "What FVD does WorldSim reach?"})

    [answer] = telemetry.spans_named("answer")
    trace = _of_trace(answer, telemetry.spans)
    [request] = [span for span in trace if span.kind is SpanKind.SERVER]
    assert str(request.name).endswith("/research-runs")
    steps = {str((s.attributes or {})["research.step"]) for s in trace if s.name == "answer.step"}
    assert steps == {"retrieve", "draft", "check", "counterevidence"}
    assert {"retrieval", "retrieval.path"} <= {span.name for span in trace}
    # Every part hangs on another one of the same trace, up to the request.
    ids = {span.context.span_id for span in trace}
    assert [span.name for span in trace if span.parent and span.parent.span_id not in ids] == []


def test_a_paper_that_waits_for_the_index_does_not_grow_its_trace(
    http: TestClient, deployment: Deployment, owner_engine: Engine, telemetry: Telemetry
) -> None:
    """The worker looks at the index every few seconds, for hours when the index is down."""
    lab = _lab(http, owner_engine, "patient")
    uploaded = upload(http, lab, paper("Patient"))

    def index_is_down(event: OutboxMessage) -> None:
        raise RuntimeError("no index")

    def look() -> None:
        with owner_engine.begin() as connection:
            as_tenant(connection, lab.tenant_id)
            connection.execute(
                text("UPDATE ingestion_jobs SET available_at = now() - interval '1 minute'")
            )
        deployment.worker({INGESTED_EVENT: index_is_down}).run(drain=True)

    look()
    [request] = telemetry.spans_named(UPLOAD)
    before = _of_trace(request, telemetry.spans)
    for _ in range(3):
        look()

    assert before
    assert _of_trace(request, telemetry.spans) == before
    job = lab.viewer.get(f"{lab.base}/ingestion-jobs/{uploaded['job']['id']}")
    assert job["state"] == IngestionState.INDEXING.value


def test_a_write_into_another_tenant_is_refused_counted_and_logged(
    http: TestClient, owner_engine: Engine, app_engine: Engine, telemetry: Telemetry
) -> None:
    """What the alert TenantBoundaryViolation rests on: row-level security itself says no."""
    mine, theirs = (_lab(http, owner_engine, name) for name in ("mine", "theirs"))

    with (
        pytest.raises(PermissionDeniedError),
        PostgresUnitOfWorkFactory(app_engine).begin(mine.tenant_id) as uow,
    ):
        PostgresActivityLog(uow.activity._connection, theirs.tenant_id).record(
            actor=None, action="paper.registered", object_type="paper", object_id=uuid4()
        )

    refused = telemetry.values(metrics.BOUNDARY_VIOLATIONS, boundary="row_level_security")
    assert refused == [1]
    assert "tenant_boundary.refused" in {line["event"] for line in telemetry.log_records}


def _of_trace(request: ReadableSpan, spans: Sequence[ReadableSpan]) -> list[ReadableSpan]:
    return [span for span in spans if span.context.trace_id == request.context.trace_id]


# -------------------------------------------------------------------------------------- queues
def _waiting(monitor: PostgresMonitor, queue: str) -> int:
    return sum(count.waiting for count in monitor.queues() if count.queue == queue)


def test_the_queues_are_counted_for_all_tenants_without_naming_any(
    http: TestClient, deployment: Deployment, owner_engine: Engine, app_engine: Engine
) -> None:
    deployment.worker().run(drain=True)
    monitor = PostgresMonitor(deployment.settings.database_url)
    jobs, events = _waiting(monitor, "ingestion_jobs"), _waiting(monitor, "outbox_events")

    for name in ("first", "second"):
        lab = _lab(http, owner_engine, name)
        upload(http, lab, paper(name))
        lab.paper()

    counts = monitor.queues()
    assert _waiting(monitor, "ingestion_jobs") == jobs + 2
    assert _waiting(monitor, "outbox_events") >= events + 2
    [uploaded] = [c for c in counts if c.label == "UPLOADED"]
    assert uploaded.oldest_seconds is not None
    assert uploaded.oldest_seconds >= 0
    # Names from the code are all that is returned.
    labels = {count.label for count in counts if count.queue == "ingestion_jobs"}
    assert labels <= {state.value for state in IngestionState}
    with app_engine.connect() as connection:
        result = connection.execute(text("SELECT * FROM work_queue_statistics()"))
        assert set(result.keys()) == {"queue", "label", "waiting", "failing", "oldest_seconds"}
        # The tables themselves stay closed to a connection that names no tenant.
        for table in ("ingestion_jobs", "outbox_events"):
            seen = connection.execute(text(f"SELECT count(*) FROM {table}"))  # noqa: S608
            assert seen.scalar_one() == 0
    deployment.worker().run(drain=True)
