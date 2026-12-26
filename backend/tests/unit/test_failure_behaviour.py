"""What a caller gets when something the server depends on fails (docs/operations/failure-modes.md).

No service has to be stopped here: the failures are made with local servers that misbehave and
with the errors the drivers raise. Real services are stopped in tests/resilience.
"""

import asyncio
import errno
import http.server
import re
import socket
import threading
import time
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import anthropic
import openai
import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from pydantic import BaseModel
from qdrant_client.http.exceptions import ResponseHandlingException
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.api.unexpected import UnexpectedErrorMiddleware
from app.application.system.readiness import CallableProbe, ReadinessService
from app.domain.ai.models import ProviderId
from app.domain.common.errors import NotFoundError, UnavailableError
from app.domain.ingestion.models import IngestionFailure, is_retryable
from app.domain.vocabulary import FailureClass
from app.infrastructure.llm.anthropic_chat import AnthropicChat
from app.infrastructure.llm.openai_chat import OpenAICompatibleChat
from app.infrastructure.postgres.outages import outage_of, outages_reported
from app.infrastructure.retrieval.qdrant import _KEYWORD_FIELDS, QdrantChunkIndex
from app.infrastructure.storage import FilesystemBlobStore
from app.infrastructure.storage.s3 import S3BlobStore

APP_DIR = Path(__file__).resolve().parents[2] / "app"
KEY = "tenants/00000000-0000-0000-0000-000000000001/file.pdf"


# ------------------------------------------------------------------------- health and ready
def test_readiness_answers_in_time_when_a_dependency_never_does() -> None:
    release = threading.Event()
    service = ReadinessService(
        [
            CallableProbe("database", lambda: True),
            CallableProbe("search_index", lambda: release.wait(60)),
        ],
        deadline_seconds=0.3,
    )
    try:
        since = time.monotonic()
        report = service.run()
        assert time.monotonic() - since < 2
        assert report.checks == {"database": True, "search_index": False}
    finally:
        release.set()


def test_checks_during_a_long_outage_do_not_pile_up_and_the_recovery_is_seen() -> None:
    down = threading.Event()
    release = threading.Event()
    calls: list[float] = []

    def probe() -> bool:
        calls.append(time.monotonic())
        return True if not down.is_set() else release.wait(60)

    service = ReadinessService([CallableProbe("database", probe)], deadline_seconds=0.05)
    down.set()
    for _ in range(20):
        assert service.run().ready is False
    assert len(calls) <= 3  # the rest did not start another thread that waits
    down.clear()
    release.set()
    end = time.monotonic() + 5
    while not service.run().ready:
        assert time.monotonic() < end
        time.sleep(0.02)


def test_health_answers_while_every_worker_thread_waits_for_a_dependency(app: FastAPI) -> None:
    """A liveness check that queues behind stuck requests gets a healthy process restarted."""
    release = threading.Event()

    @app.get("/stuck")
    def stuck() -> str:
        release.wait(60)
        return "done"

    with TestClient(app) as client:
        threads = [
            threading.Thread(target=client.get, args=("/stuck",), daemon=True) for _ in range(60)
        ]
        for thread in threads:
            thread.start()
        try:
            time.sleep(0.5)
            for path, expected in (("/api/v1/health", 200), ("/api/v1/health/ready", 200)):
                since = time.monotonic()
                assert client.get(path).status_code == expected
                assert time.monotonic() - since < 2
        finally:
            release.set()
            for thread in threads:
                thread.join(timeout=30)


# --------------------------------------------------------------------------- error answers
def test_an_unexpected_error_is_a_problem_document_that_shows_nothing(app: FastAPI) -> None:
    @app.get("/broken")
    def broken() -> None:
        raise RuntimeError("password=hunter2 at 10.0.0.5")

    origin = "http://localhost:5173"
    with TestClient(app, raise_server_exceptions=False) as client:
        response = client.get("/broken", headers={"Origin": origin})
    assert response.status_code == 500
    assert response.headers["content-type"] == "application/problem+json"
    assert response.json()["code"] == "internal_error"
    assert "hunter2" not in response.text
    assert "RuntimeError" not in response.text
    # Without this header a browser reports a network failure instead of the message.
    assert response.headers["access-control-allow-origin"] == origin


class _Refused(psycopg.OperationalError):
    """As the driver raises it when nothing listens: no SQLSTATE."""


def _database_error(state: type[psycopg.Error] | None) -> OperationalError:
    detail = 'connection to "db.internal", port 5432 failed for user "research_app"'
    return OperationalError("SELECT 1", {}, (state or _Refused)(detail))


@pytest.mark.parametrize(
    "error",
    [
        _database_error(None),
        _database_error(psycopg.errors.AdminShutdown),
        _database_error(psycopg.errors.CannotConnectNow),
        _database_error(psycopg.errors.DiskFull),
        _database_error(psycopg.errors.TooManyConnections),
        _database_error(psycopg.errors.DeadlockDetected),
        PoolTimeoutError("QueuePool limit of size 5 overflow 10 reached"),
    ],
)
def test_a_database_that_cannot_be_used_is_an_outage_without_details(error: Exception) -> None:
    with pytest.raises(UnavailableError) as reported, outages_reported():
        raise error
    for internal in ("db.internal", "5432", "research_app", "QueuePool", "SELECT"):
        assert internal not in reported.value.detail


def test_a_wrong_statement_is_not_an_outage() -> None:
    """Otherwise a defect would be repeated for ever as if the database were down."""
    broken = IntegrityError("INSERT", {}, psycopg.errors.UniqueViolation("duplicate key"))
    assert outage_of(broken) is None
    assert outage_of(OperationalError("SELECT", {}, psycopg.errors.QueryCanceled("x"))) is None
    with pytest.raises(IntegrityError), outages_reported():
        raise broken


# ---------------------------------------------------------------------------- object storage
def _s3(url: str) -> S3BlobStore:
    # The word is a placeholder: nothing checks it. gitleaks:allow
    return S3BlobStore(bucket="b", endpoint_url=url, access_key="x", secret_key="x")


def test_a_store_that_is_down_is_an_outage_and_does_not_stop_the_start() -> None:
    with socket.socket() as unused:
        unused.bind(("127.0.0.1", 0))
        url = f"http://127.0.0.1:{unused.getsockname()[1]}"
    store = _s3(url)  # starting must work while the store is down
    # At the same time: Windows takes seconds to refuse a connection, and each is tried again.
    with ThreadPoolExecutor(4) as pool:
        reachable = pool.submit(store.reachable)
        calls: list[Future[Any]] = [
            pool.submit(store.get, KEY),
            pool.submit(store.exists, KEY),
            pool.submit(store.put, KEY, b"data", "application/pdf"),
        ]
        assert reachable.result() is False
        for call in calls:
            with pytest.raises(UnavailableError) as reported:
                call.result()
            assert "127.0.0.1" not in reported.value.detail


def test_a_failed_write_on_disk_keeps_the_old_file_and_leaves_no_half_one(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = FilesystemBlobStore(tmp_path)
    store.put(KEY, b"old", "application/pdf")
    written = Path.write_bytes

    def full(path: Path, data: bytes) -> int:
        written(path, data[:1])
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    with monkeypatch.context() as patched:
        patched.setattr(Path, "write_bytes", full)
        with pytest.raises(UnavailableError) as reported:
            store.put(KEY, b"new content", "application/pdf")
    assert str(tmp_path) not in reported.value.detail
    assert store.get(KEY) == b"old"
    assert [path.name for path in tmp_path.rglob("*") if path.is_file()] == ["file.pdf"]


# --------------------------------------------------------------------------- misbehaving servers
class _Misbehaving(http.server.ThreadingHTTPServer):
    daemon_threads = True
    mode = ""

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Clients hang up on these answers; that is the point."""


class _Handler(http.server.BaseHTTPRequestHandler):
    server: _Misbehaving

    def log_message(self, format: str, *args: Any) -> None: ...

    def _answer(self, status: int, media_type: str, body: bytes, missing: int = 0) -> None:
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body) + missing))
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = bool(missing)

    def do_POST(self) -> None:
        self.rfile.read(int(self.headers.get("Content-Length", 0)))
        start = (
            b'event: message_start\ndata: {"type":"message_start","message":{"id":"m","type":'
            b'"message","role":"assistant","content":[],"model":"x","stop_reason":null,'
            b'"stop_sequence":null,"usage":{"input_tokens":1,"output_tokens":1}}}\n\n'
        )
        match self.server.mode:
            case "hang":
                time.sleep(3)
            case "429":
                self._answer(429, "application/json", b'{"error":{"message":"internal-host-7"}}')
            case "500":
                self._answer(500, "text/plain", b"internal-host-7")
            case "web page":
                self._answer(200, "text/html", b"<html>internal-host-7</html>")
            case "not JSON":
                self._answer(200, "application/json", b"{nope")
            case "cut":
                self._answer(200, "application/json", b'{"choices": [', missing=500)
            case "another object":
                self._answer(200, "application/json", b'{"hello": "world"}')
            case "no message":
                body = b'{"choices":[{"message":null,"finish_reason":"stop"}]}'
                self._answer(200, "application/json", body)
            case "stream of garbage":
                body = b"event: message_start\ndata: {nope\n\n"
                self._answer(200, "text/event-stream", body)
            case "empty stream":
                self._answer(200, "text/event-stream", b"")
            case "cut stream":
                self._answer(200, "text/event-stream", start, missing=5000)

    do_PUT = do_GET = do_HEAD = do_POST  # noqa: N815 - the names the base class calls


@pytest.fixture
def server() -> Iterator[_Misbehaving]:
    misbehaving = _Misbehaving(("127.0.0.1", 0), _Handler)
    threading.Thread(target=misbehaving.serve_forever, daemon=True).start()
    yield misbehaving
    misbehaving.shutdown()
    misbehaving.server_close()


class _Answer(BaseModel):
    value: int


COMMON = ("hang", "429", "500", "web page", "not JSON", "cut", "another object")


@pytest.mark.parametrize(
    ("provider", "mode"),
    [
        *(("openai", mode) for mode in (*COMMON, "no message")),
        *(("anthropic", mode) for mode in (*COMMON, "stream of garbage", "empty stream",
                                           "cut stream")),
    ],
)  # fmt: skip
def test_whatever_a_provider_sends_is_a_failure_that_is_tried_again(
    server: _Misbehaving, provider: str, mode: str
) -> None:
    server.mode = mode
    base = f"http://127.0.0.1:{server.server_port}"
    chat: OpenAICompatibleChat | AnthropicChat
    if provider == "openai":
        client = openai.OpenAI(api_key="x", base_url=f"{base}/v1", max_retries=0, timeout=0.5)
        chat = OpenAICompatibleChat(client, ProviderId.OPENAI, "model")
    else:
        chat = AnthropicChat(
            anthropic.Anthropic(api_key="x", base_url=base, max_retries=0, timeout=0.5), "model"
        )
    with pytest.raises(IngestionFailure) as failed:
        chat.structured("system", "user", _Answer, max_output_tokens=10, effort="low")
    expected = FailureClass.TIMEOUT if mode == "hang" else FailureClass.PROVIDER_ERROR
    assert failed.value.failure_class is expected
    assert is_retryable(expected)
    assert "internal-host-7" not in str(failed.value)


@pytest.mark.parametrize("mode", ["500", "web page"])
def test_a_store_that_answers_nonsense_is_an_outage_and_not_a_missing_file(
    server: _Misbehaving, mode: str
) -> None:
    """ "Missing" would end a job for good; an outage lets it wait."""
    server.mode = mode
    store = _s3(f"http://127.0.0.1:{server.server_port}")
    if mode == "500":
        with pytest.raises(UnavailableError):
            store.put(KEY, b"data", "application/pdf")
        with pytest.raises(UnavailableError):
            store.get(KEY)
        assert store.reachable() is False
    else:
        assert store.get(KEY).startswith(b"<html>")  # the checksum of the record catches this


# --------------------------------------------------------------------------- the search index
class _SlowQdrant:
    """A server on which creating the third index of a new collection times out, once."""

    def __init__(self) -> None:
        self.indexes: list[str] = []
        self.exists = False
        self.fail_at: int | None = 2

    def collection_exists(self, _: str) -> bool:
        return self.exists

    def create_collection(self, **_: Any) -> None:
        self.exists = True

    def get_collection(self, _: str) -> Any:
        vectors = {"dense": SimpleNamespace(size=4)}
        config = SimpleNamespace(params=SimpleNamespace(vectors=vectors))
        return SimpleNamespace(config=config, payload_schema=dict.fromkeys(self.indexes))

    def create_payload_index(self, _: str, field: str, *, field_schema: Any) -> None:
        if len(self.indexes) == self.fail_at:
            self.fail_at = None
            raise ResponseHandlingException(TimeoutError("timed out"))
        assert field not in self.indexes
        self.indexes.append(field)


def test_a_search_index_whose_creation_was_interrupted_is_completed() -> None:
    """Otherwise every later search of every tenant scans the whole collection, for good."""
    server = _SlowQdrant()

    def process() -> QdrantChunkIndex:
        return QdrantChunkIndex(server, collection="c", embedding_key="e", dimensions=4)  # type: ignore[arg-type]

    with pytest.raises(UnavailableError):
        process().ensure()
    assert len(server.indexes) == 2
    process().ensure()  # the next attempt, or another process
    assert set(server.indexes) == set(_KEYWORD_FIELDS)


def test_a_missing_object_is_still_told_apart_from_an_outage(tmp_path: Path) -> None:
    with pytest.raises(NotFoundError):
        FilesystemBlobStore(tmp_path).get(KEY)


def test_an_error_after_the_answer_has_started_is_not_answered_twice() -> None:
    sent: list[Any] = []

    async def breaks_late(scope: Any, receive: Any, send: Any) -> None:
        await send({"type": "http.response.start", "status": 200, "headers": []})
        raise RuntimeError("late")

    async def send(message: Any) -> None:
        sent.append(message["type"])

    middleware = UnexpectedErrorMiddleware(breaks_late)
    with pytest.raises(RuntimeError, match="late"):
        asyncio.run(middleware({"type": "http", "path": "/"}, None, send))  # type: ignore[arg-type]
    assert sent == ["http.response.start"]
