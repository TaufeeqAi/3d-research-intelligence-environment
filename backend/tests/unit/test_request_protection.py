"""What every answer of the API carries, and whom it does not answer (SEC-RQ-5 to SEC-RQ-7)."""

import asyncio
from collections.abc import Iterable, Mapping
from types import SimpleNamespace
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI
from starlette.datastructures import Headers
from starlette.types import Message

from app.api.dependencies import get_principal
from app.core.config import Settings
from app.domain.identity.models import Principal
from app.main import create_app
from tests.support.asgi import Answer, ask, scope_of

WEB = "http://localhost:5173"
DESKTOP = "tauri://localhost"
ADA = Principal(user_id=UUID(int=3), tenant_id=UUID(int=4), display_name="Ada", roles={})

FIXED = {
    "x-content-type-options": "nosniff",
    "referrer-policy": "no-referrer",
    "cross-origin-resource-policy": "same-origin",
    "cross-origin-opener-policy": "same-origin",
    "cache-control": "no-store",
}


def _ask(
    app: FastAPI,
    method: str = "GET",
    path: str = "/api/v1/health",
    headers: Mapping[str, str] | Iterable[tuple[str, str]] = (),
    **kwargs: Any,
) -> Answer:
    return asyncio.run(ask(app, method, path, headers, **kwargs))


def _app(settings: Settings, **changes: Any) -> FastAPI:
    return create_app(settings.model_copy(update=changes))


# ------------------------------------------------------------------------- every answer
def _protected(answer: Answer) -> None:
    for name, value in FIXED.items():
        assert answer.headers.getlist(name) == [value], (answer.status, name)
    [policy] = answer.headers.getlist("content-security-policy")
    assert policy.startswith("default-src 'none'")
    assert "frame-ancestors 'none'" in policy
    assert "camera=()" in answer.headers["permissions-policy"]
    assert len(answer.headers.getlist("x-request-id")) == 1
    assert "server" not in answer.headers
    assert "x-powered-by" not in answer.headers


def test_every_answer_carries_the_headers_whatever_its_status(settings: Settings) -> None:
    app = _app(settings, limit_public=2, request_max_header_bytes=4096)
    preflight = {"origin": WEB, "access-control-request-method": "GET"}
    answers = {
        200: _ask(app),
        401: _ask(app, path="/api/v1/me"),
        404: _ask(app, path="/api/v1/nothing"),
        405: _ask(app, "DELETE", "/api/v1/health"),
        403: _ask(app, headers={"origin": "https://evil.example"}),
        431: _ask(app, headers={"x-long": "x" * 5_000}),
        429: [_ask(app, path="/api/v1/meta") for _ in range(3)][-1],
    }
    allowed = _ask(app, "OPTIONS", "/api/v1/me", preflight)

    assert {status: answer.status for status, answer in answers.items()} == {
        status: status for status in answers
    }
    for answer in (*answers.values(), allowed):
        _protected(answer)


def test_an_error_nobody_expected_is_answered_like_every_other(app: FastAPI) -> None:
    """The framework answers it outside of all middlewares: a web page would not be told that
    the server failed, only that the network did, and no answer would name the request."""

    def broken() -> None:
        raise RuntimeError("password=hunter2")

    app.dependency_overrides[get_principal] = broken
    sent: list[Message] = []

    async def receive() -> Message:
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: Message) -> None:
        sent.append(message)

    scope = scope_of(app, "GET", "/api/v1/me", {"origin": WEB, "x-request-id": "abc"})
    asyncio.run(app(scope, receive, send))  # logged by the middleware that answers
    start, *parts = sent
    assert "http.response.start" not in [part["type"] for part in parts]
    answer = Answer(
        start["status"],
        Headers(raw=start["headers"]),
        b"".join(part.get("body", b"") for part in parts),
    )
    assert (answer.status, answer.code) == (500, "internal_error")
    assert b"hunter2" not in answer.body
    assert answer.headers["x-request-id"] == "abc"
    assert answer.headers["access-control-allow-origin"] == WEB
    _protected(answer)


def test_browsers_are_told_to_use_only_https_where_it_is_deployed(settings: Settings) -> None:
    def hsts(environment: str) -> str | None:
        app = _app(settings, environment=environment, allowed_hosts=["testserver"])
        return _ask(app).headers.get("strict-transport-security")

    assert hsts("production") == hsts("staging") == "max-age=31536000"
    assert hsts("local") is None


def test_an_invalid_request_is_not_repeated_in_the_answer(app: FastAPI) -> None:
    """The framework puts what was sent into its answer: a provider key with a typing error in
    another field would come back, into logs of proxies and the browser's console."""
    app.dependency_overrides[get_principal] = lambda: ADA
    [path] = [
        template.replace("{organization_id}", "11111111-1111-4111-8111-111111111111")
        for template, methods in app.openapi()["paths"].items()
        if methods.get("post", {}).get("operationId") == "createProviderCredential"
    ]
    body = b'{"provider": "nobody", "api_key": "not-a-real-key-1234", "label": 5}'
    answer = _ask(app, "POST", path, {"content-type": "application/json"}, body=body)

    assert answer.status == 422
    assert b"not-a-real-key" not in answer.body
    assert {"type", "loc", "msg"} == set(answer.json()["detail"][0])


class OneFile:
    """A library whose only file has the type that somebody wrote down for it."""

    def __init__(self, media_type: str) -> None:
        self._media_type = media_type

    def asset_content(self, *_: object) -> tuple[SimpleNamespace, bytes]:
        asset = SimpleNamespace(media_type=self._media_type, sha256="ab" * 32)
        return asset, b"<script>alert(1)</script>"


@pytest.mark.parametrize(
    ("media_type", "sent_as", "disposition"),
    [
        ("application/pdf", "application/pdf", "inline"),
        ("text/html", "application/octet-stream", "attachment"),
        ("image/svg+xml", "application/octet-stream", "attachment"),
    ],
)
def test_nothing_in_a_stored_file_can_run(
    app: FastAPI, media_type: str, sent_as: str, disposition: str
) -> None:
    app.dependency_overrides[get_principal] = lambda: ADA
    app.state.documents = OneFile(media_type)
    path = f"/api/v1/workspaces/{UUID(int=1)}/assets/{UUID(int=2)}/content"
    answer = _ask(app, path=path)

    assert answer.status == 200
    assert answer.headers["content-type"] == sent_as
    assert answer.headers["content-disposition"].startswith(f"{disposition}; filename=")
    assert "sandbox" in answer.headers["content-security-policy"]
    assert answer.headers["x-content-type-options"] == "nosniff"
    assert answer.headers["cache-control"] == "private, no-store"


# ------------------------------------------------------------------------------- origins
@pytest.mark.parametrize("origin", [WEB, DESKTOP, "http://tauri.localhost"])
def test_the_apps_can_read_answers_and_how_long_to_wait(app: FastAPI, origin: str) -> None:
    answer = _ask(app, headers={"origin": origin})

    assert answer.status == 200
    assert answer.headers["access-control-allow-origin"] == origin
    exposed = answer.headers["access-control-expose-headers"].lower()
    for name in ("retry-after", "ratelimit", "ratelimit-policy", "x-request-id"):
        assert name in exposed.split(", ")
    assert "access-control-allow-credentials" not in answer.headers


@pytest.mark.parametrize(
    "origin",
    [
        "https://evil.example",
        "null",
        "http://localhost:5173.evil.example",
        "http://localhost:51730",
        "http://localhost",
        "https://localhost:5173",
        "http://evil.localhost:5173",
        "http://localhost:5173@evil.example",
        "tauri://localhost.evil.example",
        "tauri://evil",
        "HTTP://LOCALHOST:5173/",
        "http://[",
        "",
    ],
)
def test_a_page_from_anywhere_else_gets_nothing(app: FastAPI, origin: str) -> None:
    preflight = {"origin": origin, "access-control-request-method": "POST"}
    for answer in (
        _ask(app, headers={"origin": origin}),
        _ask(app, "OPTIONS", "/api/v1/workspaces", preflight),
        _ask(app, "POST", "/api/v1/workspaces", {"origin": origin}, body=b"{}"),
    ):
        assert (answer.status, answer.code) == (403, "origin_not_allowed")
        assert not [name for name in answer.headers if name.startswith("access-control")]


def test_a_page_served_under_the_name_of_the_api_may_use_it(settings: Settings) -> None:
    """The web app behind the same proxy: the browser sends its origin with every change."""
    app = _app(settings, allowed_hosts=["research.example.org"], cors_origins=[])
    host = {"host": "research.example.org"}

    assert _ask(app, headers={**host, "origin": "https://research.example.org"}).status == 200
    assert _ask(app, headers={**host, "origin": "https://other.example.org"}).status == 403


# --------------------------------------------------------------------------------- names
@pytest.mark.parametrize(
    ("host", "known"),
    [
        ("research.example.org", True),
        ("RESEARCH.example.org:8443", True),
        ("research.example.org.", True),
        ("eu.labs.example.org", True),
        ("labs.example.org", False),
        ("evil-labs.example.org", False),
        ("research.example.org.evil.example", False),
        ("evil.example", False),
        ("127.0.0.1", False),
        ("research.example.org@evil.example", False),
        ("[", False),
        ("", False),
    ],
)
def test_a_deployed_server_answers_only_to_its_own_names(
    settings: Settings, host: str, known: bool
) -> None:
    app = _app(settings, allowed_hosts=["research.example.org", "*.labs.example.org"])
    answer = _ask(app, path="/api/v1/meta", headers={"host": host})

    assert answer.status == (200 if known else 400)
    if not known:
        assert answer.code == "unknown_host"
        assert not host or host not in answer.json()["detail"]


def test_two_names_in_one_request_are_none(settings: Settings) -> None:
    app = _app(settings, allowed_hosts=["research.example.org"])
    twice = [("host", "research.example.org"), ("host", "evil.example")]

    assert _ask(app, path="/api/v1/meta", headers=twice).status == 400


def test_a_load_balancer_can_ask_for_health_by_address(settings: Settings) -> None:
    app = _app(settings, allowed_hosts=["research.example.org"])

    assert _ask(app, headers={"host": "10.0.0.7:8000"}).status == 200


def test_a_name_somebody_points_at_this_computer_is_refused(settings: Settings) -> None:
    """A page of evil.example that lets its name lead to 127.0.0.1 counts as the same origin
    for a browser. Local development trusts a header for signing in."""
    app = _app(settings, environment="local")

    evil = {"host": "evil.example:8000", "origin": "http://evil.example:8000"}
    assert _ask(app, path="/api/v1/meta", headers=evil).code == "unknown_host"
    for host in ("127.0.0.1:8000", "localhost:8000", "[::1]:8000", "api:8000"):
        assert _ask(app, path="/api/v1/meta", headers={"host": host}).status == 200


# --------------------------------------------------------------------------- description
def test_the_description_of_the_api_is_only_served_where_it_is_wanted(
    settings: Settings,
) -> None:
    def status(**changes: Any) -> set[int]:
        app = _app(settings, allowed_hosts=["testserver"], **changes)
        return {_ask(app, path=path).status for path in ("/api/docs", "/api/v1/openapi.json")}

    assert status(environment="production") == status(environment="staging") == {404}
    assert status(environment="production", api_docs=True) == {200}
    assert status(environment="local") == {200}
    assert status(environment="local", api_docs=False) == {404}


def test_only_the_page_that_describes_the_api_may_run_scripts(app: FastAPI) -> None:
    page = _ask(app, path="/api/docs")

    assert "cdn.jsdelivr.net" in page.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in page.headers["content-security-policy"]
    assert "script-src" not in _ask(app).headers["content-security-policy"]
