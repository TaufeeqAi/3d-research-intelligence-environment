"""The routes of the running application, and requests made from what is declared for them."""

import re
from collections.abc import Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from fastapi import FastAPI
from fastapi.testclient import TestClient
from httpx2 import Response

from tests.integration.conftest import Api
from tests.integration.isolation.declared import OPERATIONS, PATH, Call, filled, places
from tests.support.pdf import table_paper

_PARAMETER = re.compile(r"{(\w+)(?::\w+)?}")


@dataclass(frozen=True)
class Route:
    method: str
    path: str
    operation: str | None


def routes_of(app: FastAPI) -> list[Route]:
    """Every route the application answers, also those left out of the API description."""
    return list(_walk(app.routes))


def _walk(routes: Any) -> Iterator[Route]:
    for route in routes:
        nested = getattr(route, "effective_candidates", None)
        if nested is not None:
            yield from _walk(nested())
            continue
        methods = getattr(route, "methods", None)
        path = getattr(route, "path", None)
        # A mount, a WebSocket or anything else without methods would escape these tests.
        assert methods, f"{route!r} is a kind of route the isolation tests do not know"
        assert path, route
        for method in sorted(set(methods) - {"HEAD"}):
            yield Route(method, path, getattr(route, "operation_id", None))


def identifiers_accepted(document: Mapping[str, Any]) -> dict[str, set[str]]:
    """Per operation, where its description accepts an identifier: ``query.project_id``."""
    schemas = document["components"]["schemas"]

    def walk(schema: Mapping[str, Any], path: str, seen: tuple[str, ...] = ()) -> Iterator[str]:
        if "$ref" in schema:
            name = schema["$ref"].rsplit("/", 1)[-1]
            if name not in seen:
                yield from walk(schemas[name], path, (*seen, name))
            return
        if schema.get("format") == "uuid":
            yield path
        for key in ("anyOf", "oneOf", "allOf"):
            for option in schema.get(key, []):
                yield from walk(option, path, seen)
        if isinstance(schema.get("items"), Mapping):
            yield from walk(schema["items"], path, seen)
        for name, item in schema.get("properties", {}).items():
            yield from walk(item, f"{path}.{name}", seen)

    accepted: dict[str, set[str]] = {}
    for path_item in document["paths"].values():
        for operation in path_item.values():
            found: set[str] = set()
            for parameter in operation.get("parameters", []):
                found.update(walk(parameter["schema"], f"{parameter['in']}.{parameter['name']}"))
            for content in operation.get("requestBody", {}).get("content", {}).values():
                found.update(walk(content["schema"], "body"))
            accepted[operation["operationId"]] = found
    return accepted


@dataclass(frozen=True)
class Request:
    """One declared request of a route, to be sent with one set of identifiers or another."""

    route: Route
    call: Call

    @property
    def reads(self) -> bool:
        return self.route.method == "GET"

    def _path(self) -> dict[str, str]:
        assert self.route.operation is not None
        named = OPERATIONS[self.route.operation].path
        return {name: named.get(name) or PATH[name] for name in _PARAMETER.findall(self.route.path)}

    def places(self) -> dict[str, str]:
        """Where an identifier stands, and which record it names."""
        return {
            **dict(places(self._path(), "path")),
            **dict(places(self.call.query, "query")),
            **dict(places(self.call.json, "body")),
        }

    def send(
        self,
        client: TestClient,
        person: Api | None,
        ids: Mapping[str, str],
        swapped: Mapping[str, str] | None = None,
    ) -> Response:
        swapped = swapped or {}
        path = filled(self._path(), ids, "path", swapped)
        extra: dict[str, Any] = {}
        if self.call.form is not None:
            extra["data"] = dict(self.call.form)
            pdf = table_paper("Planted", "Planted", "Planted", "1.0")
            extra["files"] = {"file": ("planted.pdf", pdf, "application/pdf")}
        elif self.call.json is not None:
            extra["json"] = filled(self.call.json, ids, "body", swapped)
        return client.request(
            self.route.method,
            _PARAMETER.sub(lambda match: str(path[match.group(1)]), self.route.path),
            params=filled(self.call.query, ids, "query", swapped),
            headers=person.headers if person else {},
            **extra,
        )


def requests_for(app: FastAPI, operation: str) -> list[Request]:
    route = next(route for route in routes_of(app) if route.operation == operation)
    return [Request(route, call) for call in OPERATIONS[operation].calls]
