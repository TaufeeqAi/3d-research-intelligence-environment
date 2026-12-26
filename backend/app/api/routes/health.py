"""Liveness and readiness endpoints.

Both must answer while everything else is stuck. During an outage the thread pool that runs the
other endpoints can fill up with requests waiting for a dependency, so neither endpoint uses it:
liveness runs on the event loop and readiness on threads of its own.
"""

from typing import Literal

import anyio.to_thread
from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel, Field

from app import __version__
from app.api.dependencies import get_app_settings, get_readiness_service
from app.api.guard import GuardedRoute

router = APIRouter(route_class=GuardedRoute, prefix="/health", tags=["system"])


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str
    version: str
    environment: str


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "unavailable"]] = Field(
        description="Result per dependency, e.g. {'database': 'ok'}"
    )


@router.get("", operation_id="getHealth", summary="Liveness: the process is running")
async def get_health(request: Request) -> HealthResponse:
    settings = get_app_settings(request)
    return HealthResponse(
        service=settings.service_name,
        version=__version__,
        environment=settings.environment,
    )


@router.get(
    "/ready",
    operation_id="getReadiness",
    summary="Readiness: dependencies needed to serve requests are reachable",
    responses={status.HTTP_503_SERVICE_UNAVAILABLE: {"model": ReadinessResponse}},
)
async def get_readiness(request: Request, response: Response) -> ReadinessResponse:
    readiness = get_readiness_service(request)
    report = await anyio.to_thread.run_sync(
        readiness.run, limiter=anyio.CapacityLimiter(1), abandon_on_cancel=True
    )
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if report.ready else "not_ready",
        checks={name: "ok" if ok else "unavailable" for name, ok in report.checks.items()},
    )
