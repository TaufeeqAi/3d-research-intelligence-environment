"""What is recorded about one request: two measurements and one log line.

Nothing the caller wrote is recorded (SEC-OB-1). The route is the template from the code, and
the logged path repeats it with the identifiers filled in, so a query string, a mistyped
identifier or a path that matches no route appears nowhere.
"""

import re
import time
from collections.abc import Mapping
from weakref import WeakKeyDictionary

from fastapi import FastAPI
from fastapi.routing import iter_route_contexts
from starlette.types import Message, Scope

from app.core.logging import get_logger
from app.core.metrics import (
    FIRST_EVENT_SECONDS,
    HTTP_SECONDS,
    METHOD,
    OTHER,
    UNMATCHED_ROUTE,
    recorder,
)

logger = get_logger("app.request")

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


_templates: WeakKeyDictionary[FastAPI, Mapping[int, str]] = WeakKeyDictionary()


def route_templates(app: FastAPI) -> Mapping[int, str]:
    """The full path of every route as written in the code, ``/api/v1/papers/{paper_id}``, by
    the identity of the route. A route itself knows only the part without the prefixes it was
    included with."""
    found = _templates.get(app)
    if found is None:
        found = {
            id(context.original_route): context.path
            for context in iter_route_contexts(app.routes)
            if context.path is not None
        }
        _templates[app] = found
    return found


def _route_template(scope: Scope) -> str:
    """The template of the route that the router matched and left in the scope."""
    return route_templates(scope["app"]).get(id(scope.get("route")), UNMATCHED_ROUTE)


def _logged_path(route: str, scope: Scope) -> str:
    for name, value in (scope.get("path_params") or {}).items():
        if _UUID.fullmatch(str(value)):
            route = route.replace(f"{{{name}}}", str(value))
    return route


def _is_event_stream(message: Message) -> bool:
    return any(
        name.lower() == b"content-type" and value.startswith(b"text/event-stream")
        for name, value in message.get("headers", [])
    )


class RequestObservation:
    """Watches one request from the outermost middleware."""

    def __init__(self, scope: Scope) -> None:
        self._scope = scope
        scope.setdefault("state", {})  # shared with the request that the routes see
        self._started = time.perf_counter()
        # A response that never started is an error of the server.
        self._status = 500
        self._acknowledged: float | None = None
        self._awaiting_first_event = False

    def sending(self, message: Message) -> None:
        """Called with every message of the response, before it is sent."""
        elapsed = time.perf_counter() - self._started
        if message["type"] == "http.response.start":
            self._status = message["status"]
            self._acknowledged = elapsed
            self._awaiting_first_event = _is_event_stream(message)
        elif self._awaiting_first_event and message.get("body"):
            self._awaiting_first_event = False
            recorder.observe(FIRST_EVENT_SECONDS, elapsed)

    def finished(self) -> None:
        elapsed = time.perf_counter() - self._started
        method = str(self._scope.get("method"))
        method = method if method in (METHOD.values or ()) else OTHER
        route = _route_template(self._scope)
        # A stream or a download may go on long after the request was acknowledged.
        recorder.observe(
            HTTP_SECONDS,
            elapsed if self._acknowledged is None else self._acknowledged,
            method=method,
            route=route,
            status_class=f"{self._status // 100}xx",
        )
        # The guard signs the caller in inside a task of its own, whose context ends with it.
        principal = self._scope["state"].get("principal")
        known = {} if principal is None else {"tenant_id": str(principal.tenant_id)}
        logger.info(
            "http.request",
            method=method,
            route=route,
            path=_logged_path(route, self._scope),
            status=self._status,
            duration_ms=round(elapsed * 1000, 2),
            **known,
        )
