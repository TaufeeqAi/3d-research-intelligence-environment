"""One request to an ASGI application, message by message.

The test client of the framework sends a request whole and waits for the whole answer. The
request limits are about what happens in between: a body that is announced wrongly, that stops
half way, or that nobody should have read.
"""

import asyncio
import json
from collections.abc import AsyncIterable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Scope

STRANGER = "203.0.113.7"


@dataclass
class Answer:
    status: int = 0
    headers: Headers = field(default_factory=Headers)
    body: bytes = b""
    ended: bool = False
    # How much of the request's body the application asked for.
    bytes_read: int = 0

    def json(self) -> Any:
        return json.loads(self.body)

    @property
    def code(self) -> str:
        return str(self.json()["code"])


def scope_of(
    app: ASGIApp,
    method: str,
    path: str,
    headers: Mapping[str, str] | Iterable[tuple[str, str]] = (),
    *,
    client: str | None = STRANGER,
) -> Scope:
    path, _, query = path.partition("?")
    pairs = list(headers.items() if isinstance(headers, Mapping) else headers)
    if not any(name.lower() == "host" for name, _ in pairs):
        pairs.insert(0, ("host", "testserver"))
    return {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": method,
        "scheme": "http",
        "path": path,
        "raw_path": path.encode(),
        "root_path": "",
        "query_string": query.encode(),
        "headers": [(name.lower().encode(), value.encode("latin-1")) for name, value in pairs],
        "client": (client, 50000) if client is not None else None,
        "server": ("testserver", 80),
        "app": app,
    }


async def _whole(body: bytes) -> AsyncIterable[bytes]:
    yield body


async def ask(
    app: ASGIApp,
    method: str,
    path: str,
    headers: Mapping[str, str] | Iterable[tuple[str, str]] = (),
    *,
    body: bytes | AsyncIterable[bytes] = b"",
    client: str | None = STRANGER,
) -> Answer:
    """Send one request. ``body`` may be an iterator that waits between its parts."""
    answer = Answer()
    parts = aiter(_whole(body) if isinstance(body, bytes) else body)
    sent = False

    async def receive() -> Message:
        nonlocal sent
        if sent:
            await asyncio.Event().wait()  # the client keeps the connection open
        try:
            part = await anext(parts)
        except StopAsyncIteration:
            sent = True
            return {"type": "http.request", "body": b"", "more_body": False}
        answer.bytes_read += len(part)
        return {"type": "http.request", "body": part, "more_body": True}

    async def send(message: Message) -> None:
        if message["type"] == "http.response.start":
            assert not answer.status, "a second answer was started"
            answer.status = message["status"]
            answer.headers = Headers(raw=message["headers"])
        elif message["type"] == "http.response.body":
            assert answer.status, "a body was sent before the answer was started"
            answer.body += message.get("body", b"")
            answer.ended = not message.get("more_body", False)

    await app(scope_of(app, method, path, headers, client=client), receive, send)
    return answer
