"""Every operation has a class, so nothing is served without a limit (SEC-RQ-1)."""

from collections import Counter
from collections.abc import Callable, Iterator

from fastapi import FastAPI
from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, iter_route_contexts

from app.api.classes import CLASSES, UPLOADS_A_FILE, class_of
from app.api.dependencies import get_principal
from app.api.guard import GuardedRoute
from app.application.limits import RequestClass
from app.core.config import Settings
from app.main import create_app

# What FastAPI serves itself. Off in staging and production unless it is asked for.
DESCRIPTIONS = {"/api/v1/openapi.json", "/api/docs", "/docs/oauth2-redirect"}


def _calls(dependant: Dependant) -> Iterator[Callable[..., object]]:
    if dependant.call is not None:
        yield dependant.call
    for child in dependant.dependencies:
        yield from _calls(child)


def _operations(app: FastAPI) -> list[APIRoute]:
    routes = [context.original_route for context in iter_route_contexts(app.routes)]
    return [route for route in routes if isinstance(route, APIRoute)]


def test_every_operation_belongs_to_exactly_one_class(app: FastAPI) -> None:
    listed = Counter(name for names in CLASSES.values() for name in names)
    served = {route.operation_id for route in _operations(app)}

    assert [name for name, times in listed.items() if times > 1] == []
    assert served - set(listed) == set(), "choose a class in app/api/classes.py"
    assert set(listed) - served == set(), "these operations do not exist any more"
    assert served >= UPLOADS_A_FILE


def test_every_route_goes_through_the_guard(app: FastAPI) -> None:
    unguarded = [
        context.path
        for context in iter_route_contexts(app.routes)
        if not isinstance(context.original_route, GuardedRoute)
    ]

    assert set(unguarded) == DESCRIPTIONS


def test_an_operation_is_served_without_signing_in_only_if_its_class_says_so(
    app: FastAPI,
) -> None:
    """The guard signs a caller in for every other class. One that is in a public class by
    mistake would be served without its limits."""
    without = {
        route.operation_id
        for route in _operations(app)
        if get_principal not in _calls(route.dependant)
    }

    assert without == CLASSES[RequestClass.PUBLIC] | CLASSES[RequestClass.EXEMPT]


def test_an_operation_nobody_classified_is_limited_like_the_most_expensive_work() -> None:
    assert class_of("somethingNew") is RequestClass.MODEL
    assert class_of(None) is RequestClass.MODEL


def test_the_descriptions_of_the_api_are_not_served_in_production(settings: Settings) -> None:
    app = create_app(settings.model_copy(update={"environment": "production"}))

    assert {context.path for context in iter_route_contexts(app.routes)} & DESCRIPTIONS == set()
