"""What every answer of the API carries, and requests that are refused whatever they ask for
(SEC-RQ-5 to SEC-RQ-7, ADR-034).

These are plain ASGI middlewares: they see each message as it is sent, so they add their headers
to streams, downloads and errors alike and hold nothing back.
"""

from collections.abc import Collection, Sequence
from urllib.parse import urlsplit

from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.api.errors import (
    ForeignOriginError,
    HeadersTooLargeError,
    UnknownHostError,
    problem_of,
    problem_response,
)
from app.core.logging import get_logger
from app.core.metrics import count_refused
from app.domain.common.errors import DomainError

logger = get_logger(__name__)

# The API answers with data. Nothing in an answer may load, run, be framed or send a form, also
# when somebody opens its address in a browser.
API_POLICY = "default-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
# The page with the interactive description runs a script from a CDN and one of its own. It is
# switched off in staging and production unless a deployment asks for it.
DOCS_POLICY = (
    "default-src 'none'; connect-src 'self'; "
    "script-src 'unsafe-inline' https://cdn.jsdelivr.net; "
    "style-src 'unsafe-inline' https://cdn.jsdelivr.net; "
    "img-src 'self' data: https://fastapi.tiangolo.com; "
    "frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
)
DOCS_PATHS = frozenset({"/api/docs", "/docs/oauth2-redirect"})

HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Permissions-Policy": (
        "camera=(), microphone=(), geolocation=(), payment=(), usb=(), serial=(), hid=()"
    ),
    # Neither stops the web and desktop apps: they read answers with CORS, which is checked by
    # the list of origins. These stop pages that embed an answer or open a window on it.
    "Cross-Origin-Resource-Policy": "same-origin",
    "Cross-Origin-Opener-Policy": "same-origin",
}
# Answers hold the data of a tenant. A route that serves something else says so itself.
NO_STORE = "no-store"

HEALTH_PATHS = frozenset({"/api/v1/health", "/api/v1/health/ready"})


async def _answer(error: DomainError, scope: Scope, receive: Receive, send: Send) -> None:
    await problem_response(problem_of(error))(scope, receive, send)


class ResponseHeadersMiddleware:
    def __init__(self, app: ASGIApp, *, hsts_seconds: int = 0) -> None:
        self._app = app
        self._headers = dict(HEADERS)
        if hsts_seconds:
            # Not for subdomains: this server does not know who uses them.
            self._headers["Strict-Transport-Security"] = f"max-age={hsts_seconds}"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self._app(scope, receive, send)
            return
        policy = DOCS_POLICY if scope["path"] in DOCS_PATHS else API_POLICY

        async def with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self._headers.items():
                    headers[name] = value
                headers.setdefault("Content-Security-Policy", policy)
                headers.setdefault("Cache-Control", NO_STORE)
            await send(message)

        await self._app(scope, receive, with_headers)


class RequestHeadMiddleware:
    """Refuses a request for what its first lines say, before anything looks at them."""

    def __init__(
        self,
        app: ASGIApp,
        *,
        origins: Collection[str],
        hosts: Sequence[str] = (),
        max_header_bytes: int,
    ) -> None:
        """``hosts``: the names of this server, with ``*.example.org`` for every name below
        one. Empty accepts any name."""
        self._app = app
        self._origins = frozenset(origins)
        self._hosts = frozenset(host.lower() for host in hosts if not host.startswith("*."))
        self._parents = tuple(host[1:].lower() for host in hosts if host.startswith("*."))
        self._max_header_bytes = max_header_bytes

    def _is_known_host(self, host: str) -> bool:
        if not self._hosts and not self._parents:
            return True
        try:
            name = (urlsplit(f"//{host}").hostname or "").rstrip(".")
        except ValueError:
            return False
        return name in self._hosts or any(name.endswith(parent) for parent in self._parents)

    def _is_own_origin(self, origin: str, host: str) -> bool:
        """Whether the page was served under the name the request was sent to: the web app
        behind the same proxy. The host has been checked by then."""
        try:
            parts = urlsplit(origin)
        except ValueError:
            return False
        return parts.scheme in {"http", "https"} and parts.netloc.lower() == host.lower() != ""

    def _problem(self, scope: Scope) -> tuple[DomainError, str] | None:
        size = len(scope.get("raw_path") or scope["path"].encode()) + len(scope["query_string"])
        size += sum(len(name) + len(value) for name, value in scope["headers"])
        if size > self._max_header_bytes:
            return (
                HeadersTooLargeError("the address and the headers of the request are too long"),
                "headers_too_large",
            )
        headers = Headers(scope=scope)
        hosts = headers.getlist("host")
        host = hosts[0] if len(hosts) == 1 else ""
        # A load balancer asks a server for its health by address.
        if scope["path"] not in HEALTH_PATHS and not self._is_known_host(host):
            return UnknownHostError("this server does not answer to this name"), "host"
        for origin in headers.getlist("origin"):
            if origin not in self._origins and not self._is_own_origin(origin, host):
                return ForeignOriginError("this website may not use the API"), "origin"
        return None

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and (problem := self._problem(scope)) is not None:
            error, reason = problem
            count_refused(reason)
            await _answer(error, scope, receive, send)
            return
        await self._app(scope, receive, send)
