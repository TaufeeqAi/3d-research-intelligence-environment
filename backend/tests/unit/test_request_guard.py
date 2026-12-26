"""What happens to a request before and while its handler runs (SEC-RQ-1 to SEC-RQ-4).

A small application with the route class of the API and handlers that can be held up. The rules
themselves are in test_request_limits.py, the routes of the API in test_request_protection.py.
"""

import asyncio
import threading
from collections.abc import AsyncIterator, Callable, Iterator
from typing import Annotated, Any
from uuid import UUID, uuid5

import pytest
from fastapi import APIRouter, Depends, FastAPI, File, Header, Request, UploadFile
from fastapi.responses import StreamingResponse
from opentelemetry.sdk.trace import TracerProvider

from app.api.dependencies import PrincipalDep, get_principal
from app.api.errors import install_error_handlers
from app.api.guard import GuardedRoute, RequestBounds, RequestGuard, RunningWork, running_work
from app.application.limits import (
    AtOnce,
    Limits,
    PerCaller,
    Quota,
    RequestClass,
    RequestLimiter,
)
from app.core import metrics
from app.domain.common.errors import UnauthenticatedError
from app.domain.identity.models import Principal
from app.infrastructure.limits import MemoryLimitStore
from tests.support.asgi import STRANGER, Answer, ask, scope_of
from tests.support.telemetry import captured

TENANT = UUID(int=1)
JSON_BYTES = 10_000
UPLOAD_BYTES = 200_000
BOUNDARY = "part"
UPLOAD = {"x-user": "ada", "content-type": f"multipart/form-data; boundary={BOUNDARY}"}
JSON = {"x-user": "ada", "content-type": "application/json"}


def _sign_in(x_user: Annotated[str | None, Header()] = None) -> Principal:
    if x_user is None:
        raise UnauthenticatedError("credentials are required")
    return Principal(tenant_id=TENANT, user_id=uuid5(TENANT, x_user), display_name=x_user, roles={})


class Held:
    """Handlers that wait until the test lets them go."""

    def __init__(self) -> None:
        self.started = threading.Semaphore(0)
        self.go_on = threading.Event()
        self.ended = threading.Semaphore(0)

    def wait(self) -> None:
        self.started.release()
        self.go_on.wait(10)
        self.ended.release()


@pytest.fixture
def held() -> Iterator[Held]:
    handlers = Held()
    yield handlers
    handlers.go_on.set()


type Build = Callable[..., FastAPI]


@pytest.fixture
def build(held: Held) -> Build:
    router = APIRouter(route_class=GuardedRoute)

    @router.post("/write", operation_id="createProject")
    def write(body: dict[str, Any], who: PrincipalDep) -> dict[str, Any]:
        return {"who": who.display_name, "keys": len(body)}

    @router.post("/upload", operation_id="uploadPaper")
    def upload(file: Annotated[UploadFile, File()], who: PrincipalDep) -> int:
        return len(file.file.read())

    @router.post("/ask", operation_id="askResearchQuestion")
    def ask_model(who: PrincipalDep) -> str:
        held.wait()
        return "answered"

    @router.post("/ask/stream", operation_id="askResearchQuestionStreamed")
    def ask_model_streamed(
        who: PrincipalDep, place: Annotated[RunningWork, Depends(running_work)]
    ) -> StreamingResponse:
        release = place.take_over()

        def work() -> None:
            held.wait()
            release()

        threading.Thread(target=work, daemon=True).start()
        return StreamingResponse(iter([b"accepted"]))

    @router.get("/download", operation_id="downloadExport")
    def download(who: PrincipalDep) -> StreamingResponse:
        async def parts() -> AsyncIterator[bytes]:
            for number in range(6):
                await asyncio.sleep(0.1)
                yield str(number).encode()

        return StreamingResponse(parts())

    @router.get("/fail", operation_id="getProject")
    def fail(who: PrincipalDep) -> None:
        raise TimeoutError("from inside")

    @router.get("/meta", operation_id="getServerMeta")
    def meta() -> str:
        return "public"

    @router.get("/health", operation_id="getHealth")
    def health(request: Request) -> bool:
        return not hasattr(request.state, "running_work")

    def make(
        *,
        amount: int = 1000,
        model: tuple[int, int, int] = (2, 3, 4),
        pause: float = 5,
        upload_seconds: float = 5,
        answer: float = 5,
        public: int = 1000,
        failed: int = 1000,
    ) -> FastAPI:
        app = FastAPI()
        app.include_router(router)
        install_error_handlers(app)
        app.dependency_overrides[get_principal] = _sign_in
        each = PerCaller(Quota(amount, 60), Quota(10 * amount, 60))
        limits = Limits(
            quotas=dict.fromkeys(RequestClass, each),
            places={RequestClass.MODEL: AtOnce(*model), RequestClass.EXPORT: AtOnce(1, 1, 1)},
            public=Quota(public, 60),
            failed_sign_ins=Quota(failed, 60),
        )
        bounds = RequestBounds(
            json_bytes=JSON_BYTES,
            upload_bytes=UPLOAD_BYTES,
            pause_seconds=pause,
            upload_seconds=upload_seconds,
            answer_seconds=answer,
            model_answer_seconds=answer,
        )
        limiter = RequestLimiter(
            limits, MemoryLimitStore(), process=MemoryLimitStore(), address_key=b"key"
        )
        app.state.request_guard = RequestGuard(limiter, bounds)
        return app

    return make


def _file(size: int) -> bytes:
    head = f'--{BOUNDARY}\r\nContent-Disposition: form-data; name="file"; filename="a.pdf"\r\n\r\n'
    return head.encode() + b"x" * size + f"\r\n--{BOUNDARY}--\r\n".encode()


async def _in_parts(body: bytes, *, size: int = 5_000, pause: float = 0) -> AsyncIterator[bytes]:
    for start in range(0, len(body), size):
        if pause:
            await asyncio.sleep(pause)
        yield body[start : start + size]


def _ask(app: FastAPI, *args: Any, **kwargs: Any) -> Answer:
    return asyncio.run(ask(app, *args, **kwargs))


# --------------------------------------------------------------------------- before the body
def test_the_file_of_somebody_who_is_not_signed_in_is_not_read(build: Build) -> None:
    """FastAPI reads a body before it asks who sent it, and writes a file to the disk."""
    headers = {name: value for name, value in UPLOAD.items() if name != "x-user"}
    answer = _ask(build(), "POST", "/upload", headers, body=_in_parts(_file(100_000)))

    assert (answer.status, answer.code) == (401, "unauthenticated")
    assert answer.bytes_read == 0


def test_the_file_of_somebody_over_the_limit_is_not_read(build: Build) -> None:
    app = build(amount=1)
    assert _ask(app, "POST", "/upload", UPLOAD, body=_in_parts(_file(100_000))).status == 200
    answer = _ask(app, "POST", "/upload", UPLOAD, body=_in_parts(_file(100_000)))

    assert (answer.status, answer.code) == (429, "rate_limited")
    assert answer.headers["content-type"] == "application/problem+json"
    assert answer.headers["retry-after"] == "60"
    assert answer.headers["ratelimit"] == '"uploads";r=0;t=60'
    assert answer.headers["ratelimit-policy"] == '"uploads";q=1;w=60'
    assert answer.bytes_read == 0


def test_a_body_that_is_announced_too_large_is_not_read(build: Build) -> None:
    app = build()
    for path, headers, limit in (("/write", JSON, 10_000), ("/upload", UPLOAD, 300_000)):
        body = _in_parts(b"x" * (limit + 1))
        announced = {**headers, "content-length": str(limit + 1)}
        answer = _ask(app, "POST", path, announced, body=body)
        assert (answer.status, answer.code) == (413, "payload_too_large")
        assert answer.bytes_read == 0


# ------------------------------------------------------------------------------- while it comes
@pytest.mark.parametrize("announced", [{}, {"content-length": "10"}, {"content-length": "ten"}])
def test_the_size_of_a_body_is_limited_whatever_was_announced(
    build: Build, announced: dict[str, str]
) -> None:
    app = build()
    json = _ask(
        app, "POST", "/write", {**JSON, **announced}, body=_in_parts(b" " * 50_000, size=1_000)
    )
    file = _ask(app, "POST", "/upload", {**UPLOAD, **announced}, body=_in_parts(_file(5_000_000)))

    assert (json.status, json.code) == (413, "payload_too_large")
    assert json.bytes_read <= JSON_BYTES + 1_000
    assert (file.status, file.code) == (413, "payload_too_large")
    assert file.bytes_read <= UPLOAD_BYTES + 64 * 1024 + 5_000


def test_a_body_that_stops_half_way_is_given_up(build: Build) -> None:
    async def stopping() -> AsyncIterator[bytes]:
        yield b'{"title": '
        await asyncio.sleep(10)

    answer = _ask(build(pause=0.2), "POST", "/write", JSON, body=stopping())

    assert (answer.status, answer.code) == (408, "request_timeout")


def test_a_body_that_trickles_is_given_up_although_it_never_stops(build: Build) -> None:
    """Every part arrives in time, and the whole would take minutes."""
    slow = _in_parts(b" " * 5_000, size=1, pause=0.05)
    json = _ask(build(pause=0.3), "POST", "/write", JSON, body=slow)
    slow = _in_parts(_file(5_000), size=1, pause=0.05)
    file = _ask(build(pause=0.2, upload_seconds=0.5), "POST", "/upload", UPLOAD, body=slow)

    assert (json.status, file.status) == (408, 408)


def test_a_slow_file_has_more_time_than_the_handler(build: Build) -> None:
    slow = _in_parts(_file(20_000), size=2_000, pause=0.05)
    answer = _ask(build(answer=0.3), "POST", "/upload", UPLOAD, body=slow)

    assert (answer.status, answer.json()) == (200, 20_000)


# ----------------------------------------------------------------------------- unusable JSON
@pytest.mark.parametrize(
    ("body", "words"),
    [
        (b'{"title": "a\\u0000b"}', "cannot be stored"),
        (b'{"title": "a\\ud800b"}', "cannot be stored"),
        (b'{"a\\u0000b": 1}', "cannot be stored"),
        (b'{"estimate": NaN}', "not finite"),
        (b'{"estimate": 1e999}', "not finite"),
        (b'{"a":' + b"[" * 900 + b"]" * 900 + b"}", "nested deeper"),
        (b'{"a": [' + b"0," * 4_900 + b"0]}", None),
    ],
)
def test_json_nobody_can_use_is_refused_before_a_handler_sees_it(
    build: Build, body: bytes, words: str | None
) -> None:
    answer = _ask(build(), "POST", "/write", JSON, body=body)

    if words is None:
        assert answer.status == 200
    else:
        assert (answer.status, answer.code) == (422, "invalid_input")
        assert words in answer.json()["detail"]


def test_more_values_than_any_form_has_are_refused(build: Build) -> None:
    app = build()
    app.state.request_guard._bounds = RequestBounds(1_000_000, 1, 5, 5, 5, 5)
    answer = _ask(app, "POST", "/write", JSON, body=b'{"a": [' + b"0," * 20_000 + b"0]}")

    assert answer.status == 422
    assert "more than 20000 values" in answer.json()["detail"]


def test_a_nul_character_in_the_address_is_refused(build: Build) -> None:
    answer = _ask(build(), "GET", "/download?q=a%00b", {"x-user": "ada"})

    assert (answer.status, answer.code) == (422, "invalid_input")


# -------------------------------------------------------------------------------- long work
def test_a_handler_that_hangs_is_answered_for_and_keeps_its_place(build: Build, held: Held) -> None:
    """The thread goes on. If its place were free, asking again and again would fill the
    server with threads that nobody waits for."""
    app = build(answer=0.2, model=(1, 1, 1))

    async def scenario() -> tuple[Answer, Answer, Answer]:
        first = await ask(app, "POST", "/ask", {"x-user": "ada"})
        second = await ask(app, "POST", "/ask", {"x-user": "ada"})
        held.go_on.set()
        await asyncio.to_thread(held.ended.acquire, timeout=5)
        await asyncio.sleep(0.1)
        return first, second, await ask(app, "POST", "/ask", {"x-user": "ada"})

    first, second, third = asyncio.run(scenario())
    assert (first.status, first.code) == (504, "answer_timeout")
    assert (second.status, second.headers["retry-after"]) == (503, "5")
    assert (third.status, third.json()) == (200, "answered")


def test_work_that_outlives_its_request_keeps_the_place(build: Build, held: Held) -> None:
    app = build(model=(1, 10, 10))

    async def scenario() -> tuple[Answer, Answer, Answer]:
        first = await ask(app, "POST", "/ask/stream", {"x-user": "ada"})
        second = await ask(app, "POST", "/ask/stream", {"x-user": "ada"})
        held.go_on.set()
        await asyncio.to_thread(held.ended.acquire, timeout=5)
        await asyncio.sleep(0.1)
        return first, second, await ask(app, "POST", "/ask/stream", {"x-user": "ada"})

    first, second, third = asyncio.run(scenario())
    assert (first.status, first.body) == (200, b"accepted")
    assert (second.status, second.code) == (429, "too_many_at_once")
    assert second.headers["retry-after"] == "5"
    assert third.status == 200


def test_an_answer_that_has_started_is_not_cut(build: Build) -> None:
    """The download takes three times as long as an answer may take to start."""
    answer = _ask(build(answer=0.2), "GET", "/download", {"x-user": "ada"})

    assert (answer.status, answer.body, answer.ended) == (200, b"012345", True)


def test_a_download_gives_its_place_back_when_it_has_ended(build: Build) -> None:
    app = build()

    async def scenario() -> list[int]:
        together = [ask(app, "GET", "/download", {"x-user": "ada"}) for _ in range(2)]
        answers = [*await asyncio.gather(*together)]
        answers.append(await ask(app, "GET", "/download", {"x-user": "ada"}))
        return [answer.status for answer in answers]

    assert asyncio.run(scenario()) == [200, 503, 200]


def test_a_client_that_does_not_take_its_answer_loses_its_place(
    build: Build, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr("app.api.guard.STALLED_SECONDS", 0.2)
    app = build()

    async def scenario() -> int:
        async def receive() -> dict[str, Any]:
            await asyncio.Event().wait()
            return {}

        async def send(message: Any) -> None:
            if message["type"] == "http.response.body":
                await asyncio.Event().wait()  # nobody reads

        await app(scope_of(app, "GET", "/download", {"x-user": "ada"}), receive, send)
        await asyncio.sleep(0.05)
        return (await ask(app, "GET", "/download", {"x-user": "ada"})).status

    assert asyncio.run(scenario()) == 200


def test_a_timeout_inside_of_a_handler_is_not_taken_for_ours(build: Build) -> None:
    with pytest.raises(TimeoutError, match="from inside"):
        _ask(build(), "GET", "/fail", {"x-user": "ada"})


# --------------------------------------------------------------------------------- who asks
def test_failed_sign_ins_are_refused_by_address_and_valid_ones_never(build: Build) -> None:
    """Everybody at a university may have the same address."""
    app = build(failed=3)
    refused = [_ask(app, "POST", "/write", {}, body=b"{}") for _ in range(5)]

    assert [answer.status for answer in refused] == [401, 401, 401, 429, 429]
    assert refused[-1].headers["retry-after"] == "20"
    assert _ask(app, "POST", "/write", JSON, body=b"{}").status == 200
    assert _ask(app, "POST", "/write", {}, body=b"{}", client="198.51.100.9").status == 401


def test_a_client_cannot_escape_its_limit_by_naming_other_addresses(build: Build) -> None:
    app = build(public=3)
    statuses = [
        _ask(app, "GET", "/meta", {"x-forwarded-for": f"198.51.100.{number}"}).status
        for number in range(6)
    ]

    assert statuses == [200, 200, 200, 429, 429, 429]


def test_health_checks_are_never_refused(build: Build) -> None:
    app = build(public=1, failed=1, amount=1)

    assert all(_ask(app, "GET", "/health").json() is True for _ in range(50))


def test_an_answer_says_how_much_is_left(build: Build) -> None:
    app = build(amount=10)
    good = _ask(app, "POST", "/write", JSON, body=b"{}")
    invalid = _ask(app, "POST", "/write", JSON, body=b"[]")

    assert good.headers["ratelimit"].startswith('"writes";r=9;')
    assert invalid.status == 422
    assert invalid.headers["ratelimit"].startswith('"writes";r=8;')


def test_a_method_the_route_does_not_have_is_answered_without_the_guard(build: Build) -> None:
    app = build(failed=1)

    assert [_ask(app, "DELETE", "/write").status for _ in range(3)] == [405, 405, 405]


# -------------------------------------------------------------------------------- monitoring
def test_every_refusal_is_counted_with_its_reason(build: Build, held: Held) -> None:
    async def stopping() -> AsyncIterator[bytes]:
        yield b"{"
        await asyncio.sleep(10)

    async def scenario(app: FastAPI) -> None:
        await ask(app, "POST", "/write", JSON, body=b"x" * 20_000)
        await ask(app, "POST", "/write", JSON, body=b"{}")
        await ask(app, "POST", "/ask", {"x-user": "ada"})
        await ask(app, "POST", "/ask", {"x-user": "bob"})
        await ask(app, "POST", "/write", {**JSON, "x-user": "eve"}, body=stopping())
        held.go_on.set()

    with captured(TracerProvider()) as telemetry:
        asyncio.run(scenario(build(amount=1, model=(1, 1, 1), answer=0.2, pause=0.1)))
        counted = {
            labels["reason"]: point.value
            for labels, point in telemetry.points(metrics.HTTP_REFUSED)
            if point.value
        }

    assert counted == {
        "body_too_large": 1, "rate_limit": 1, "timeout": 2, "concurrency_limit": 1,
    }  # fmt: skip


def test_the_address_of_a_stranger_is_in_no_log_line(build: Build) -> None:
    with captured(TracerProvider()) as telemetry:
        app = build(failed=1)
        for _ in range(3):
            _ask(app, "POST", "/write", {}, body=b"{}")

    assert STRANGER not in telemetry.everything()
