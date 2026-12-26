"""Uploads that go wrong, long work and limits, through the whole API with its database
(SEC-RQ-1 to SEC-RQ-4). What the guard does message by message is in the unit tests."""

import asyncio
import threading
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from tempfile import SpooledTemporaryFile
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.core.config import Settings
from app.main import create_app
from tests.integration.conftest import Api, Lab, TestDatabaseSettings, _lab
from tests.support.asgi import Answer, ask, scope_of
from tests.support.limits import OUT_OF_THE_WAY
from tests.support.pdf import sample_paper

UPLOAD_BYTES = 200_000
BOUNDARY = "part"


@pytest.fixture(scope="module")
def storage(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("edge-objects")


@pytest.fixture(scope="module")
def make_client(
    test_database: TestDatabaseSettings, owner_engine: Engine, storage: Path
) -> Iterator[Any]:
    opened: list[TestClient] = []

    def make(**changes: Any) -> TestClient:
        values: dict[str, Any] = {
            "database_url": test_database.app_database_url,
            "storage_path": str(storage),
            "vector_backend": "memory",
            "upload_max_bytes": UPLOAD_BYTES,
            **OUT_OF_THE_WAY,
            **changes,
        }
        settings = Settings(_env_file=None, environment="test", log_level="CRITICAL", **values)
        client = TestClient(create_app(settings))
        client.__enter__()
        opened.append(client)
        return client

    yield make
    for client in opened:
        client.__exit__(None, None, None)


@pytest.fixture(scope="module")
def roomy(make_client: Any) -> TestClient:
    return make_client()  # type: ignore[no-any-return]


@pytest.fixture
def lab(roomy: TestClient, owner_engine: Engine) -> Lab:
    return _lab(roomy, owner_engine, "edge")


@pytest.fixture
def temporary_files(monkeypatch: pytest.MonkeyPatch) -> list[SpooledTemporaryFile[bytes]]:
    """Every file the form parser opens. Closing one removes it from the disk."""
    made: list[SpooledTemporaryFile[bytes]] = []

    class Watched(SpooledTemporaryFile):  # type: ignore[type-arg]
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, **kwargs)
            made.append(self)

    monkeypatch.setattr("starlette.formparsers.SpooledTemporaryFile", Watched)
    return made


def _stored(storage: Path) -> set[Path]:
    return {path for path in storage.rglob("*") if path.is_file()}


# ------------------------------------------------------------------------------ uploads
def _part(name: str, data: bytes, filename: str | None = None) -> bytes:
    file = f'; filename="{filename}"' if filename else ""
    head = f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="{name}"{file}\r\n\r\n'
    return head.encode() + data + b"\r\n"


END = f"--{BOUNDARY}--\r\n".encode()
PDF = b"%PDF-1.7\n"


def _headers(lab: Lab) -> dict[str, str]:
    return {
        "x-dev-subject": lab.researcher.subject,
        "content-type": f"multipart/form-data; boundary={BOUNDARY}",
    }


def _upload(client: TestClient, lab: Lab, body: bytes) -> Answer:
    async def parts() -> AsyncIterator[bytes]:
        for start in range(0, len(body), 20_000):
            yield body[start : start + 20_000]

    path = f"/api/v1{lab.base}/uploads"
    return asyncio.run(ask(client.app, "POST", path, _headers(lab), body=parts()))


@pytest.mark.parametrize(
    ("body", "status"),
    [
        pytest.param(
            b"".join(_part("file", PDF, f"{n}.pdf") for n in range(500)) + END, 400, id="500 files"
        ),
        pytest.param(
            _part("file", PDF, "a.pdf") + b"".join(_part("x", b"1") for _ in range(2_000)) + END,
            400,
            id="2,000 fields",
        ),
        pytest.param(
            _part("file", PDF, "a.pdf") + _part("title", b"x" * 100_000) + END,
            400,
            id="a field as large as a file",
        ),
        pytest.param(
            _part("file", PDF + b"x" * UPLOAD_BYTES, "a.pdf") + END, 413, id="a little too large"
        ),
        pytest.param(
            _part("file", PDF + b"x" * 20 * UPLOAD_BYTES, "a.pdf") + END, 413, id="far too large"
        ),
        pytest.param(_part("file", b"", "a.pdf") + END, 422, id="empty"),
        pytest.param(_part("file", b"MZ" * 1000, "a.pdf") + END, 422, id="not a PDF"),
        pytest.param(_part("title", b"no file") + END, 422, id="no file"),
        pytest.param(_part("file", PDF, "a.pdf") + _part("title", b"a\x00b") + END, 422, id="NUL"),
        pytest.param(
            _part("file", PDF, "a.pdf") + _part("version_kind", b"odd") + END,
            422,
            id="no such kind",
        ),
    ],
)
def test_an_upload_that_is_refused_leaves_nothing_behind(
    roomy: TestClient,
    lab: Lab,
    storage: Path,
    temporary_files: list[SpooledTemporaryFile[bytes]],
    body: bytes,
    status: int,
) -> None:
    before = _stored(storage)
    answer = _upload(roomy, lab, body)

    assert answer.status == status, answer.body
    assert len(temporary_files) <= 1
    assert all(file.closed for file in temporary_files)
    assert _stored(storage) == before
    assert lab.researcher.get(f"{lab.base}/papers")["items"] == []


def test_an_upload_that_breaks_off_leaves_nothing_behind(
    roomy: TestClient,
    lab: Lab,
    storage: Path,
    temporary_files: list[SpooledTemporaryFile[bytes]],
) -> None:
    before = _stored(storage)
    messages: Iterator[dict[str, Any]] = iter(
        [
            {"type": "http.request", "body": _part("file", PDF, "a.pdf")[:-2], "more_body": True},
            {"type": "http.request", "body": b"x" * 100_000, "more_body": True},
            {"type": "http.disconnect"},
        ]
    )

    async def receive() -> dict[str, Any]:
        return next(messages, {"type": "http.disconnect"})

    async def send(_: Any) -> None:
        """Nobody is there any more."""

    scope = scope_of(roomy.app, "POST", f"/api/v1{lab.base}/uploads", _headers(lab))
    asyncio.run(roomy.app(scope, receive, send))

    [file] = temporary_files
    assert file.closed
    assert _stored(storage) == before


def test_the_same_file_from_many_at_once_is_stored_once(
    roomy: TestClient, lab: Lab, storage: Path
) -> None:
    before = _stored(storage)
    paper = sample_paper(marker="sent by everybody")
    # One person may send four at once.
    start, answers = threading.Barrier(4), list[Any]()

    def send() -> None:
        start.wait()
        response = roomy.post(
            f"/api/v1{lab.base}/uploads",
            files={"file": ("paper.pdf", paper, "application/pdf")},
            headers={"x-dev-subject": lab.researcher.subject},
        )
        answers.append(response)

    threads = [threading.Thread(target=send) for _ in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()

    statuses = [answer.status_code for answer in answers]
    assert statuses.count(201) == 1, statuses
    assert set(statuses) <= {200, 201, 409}
    assert len(_stored(storage) - before) == 1
    assert len(lab.researcher.get(f"{lab.base}/papers")["items"]) == 1


def test_a_file_whose_records_are_refused_is_removed_again(lab: Lab, storage: Path) -> None:
    path = f"{lab.base}/uploads"
    lab.researcher.upload(path, sample_paper(marker="first"), doi="10.1000/one")
    lab.researcher.upload(path, sample_paper(marker="second"), arxiv_id="2401.00001")
    before = _stored(storage)

    lab.researcher.upload(
        path,
        sample_paper(marker="claims to be both"),
        expected=409,
        doi="10.1000/one",
        arxiv_id="2401.00001",
    )
    assert _stored(storage) == before


# ------------------------------------------------------------------------------- limits
def test_a_person_over_the_limit_is_told_how_long_to_wait_and_nobody_else_is(
    make_client: Any, owner_engine: Engine
) -> None:
    client = make_client(limit_reads=(5, 8))
    lab, other = _lab(client, owner_engine, "greedy"), _lab(client, owner_engine, "modest")

    answers = [lab.viewer.request("GET", "/me") for _ in range(7)]
    assert [answer.status_code for answer in answers] == [200] * 5 + [429] * 2
    refused = answers[-1]
    assert refused.headers["content-type"] == "application/problem+json"
    assert refused.json()["code"] == "rate_limited"
    assert 1 <= int(refused.headers["retry-after"]) <= 12
    assert refused.headers["ratelimit-policy"] == '"reads";q=5;w=60'

    colleague = [lab.reviewer.request("GET", "/me").status_code for _ in range(5)]
    assert colleague == [200, 200, 200, 429, 429]  # what is left of the tenant's eight
    assert [other.viewer.request("GET", "/me").status_code for _ in range(5)] == [200] * 5


def test_a_made_up_tenant_in_the_request_does_not_change_who_is_counted(
    make_client: Any, owner_engine: Engine
) -> None:
    client = make_client(limit_reads=(3, 8))
    lab = _lab(client, owner_engine, "disguised")
    statuses = [
        client.get(
            f"/api/v1/workspaces/{UUID(int=number)}/papers",
            headers={
                "x-dev-subject": lab.viewer.subject,
                "x-tenant-id": str(UUID(int=number)),
                "x-forwarded-for": f"198.51.100.{number}",
            },
        ).status_code
        for number in range(5)
    ]

    assert statuses == [404, 404, 404, 429, 429]


class SlowResearch:
    """Questions that take until the test lets them end."""

    def __init__(self) -> None:
        self.started = threading.Semaphore(0)
        self.go_on = threading.Event()

    def check_project(self, *_: object) -> None:
        """Every project is fine."""

    def ask(self, *_: object, **__: object) -> None:
        self.started.release()
        self.go_on.wait(20)
        raise ValueError("stopped")


def test_hanging_up_does_not_make_room_for_another_question(
    make_client: Any, owner_engine: Engine
) -> None:
    """A streamed answer is worked out to its end. Whoever hangs up at once and asks again would
    otherwise start as many as they like."""
    client = make_client(at_once_model_work=(2, 5, 5))
    lab = _lab(client, owner_engine, "impatient")
    research = client.app.state.research = SlowResearch()
    path = f"/api/v1{lab.base}/projects/{UUID(int=1)}/research-runs/stream"
    headers = {"x-dev-subject": lab.researcher.subject, "content-type": "application/json"}

    async def ask_and_hang_up() -> int:
        statuses: list[int] = []
        requests = iter([{"type": "http.request", "body": b'{"question": "Why?"}'}])

        async def receive() -> dict[str, Any]:
            return next(requests, {"type": "http.disconnect"})

        async def send(message: Any) -> None:
            if message["type"] == "http.response.start":
                statuses.append(message["status"])

        await client.app(scope_of(client.app, "POST", path, headers), receive, send)
        return statuses[0]

    async def scenario() -> list[int]:
        return [await ask_and_hang_up() for _ in range(4)]

    try:
        assert asyncio.run(scenario()) == [200, 200, 429, 429]
        assert Api(client, lab.researcher.subject).request("GET", "/me").status_code == 200
    finally:
        research.go_on.set()
