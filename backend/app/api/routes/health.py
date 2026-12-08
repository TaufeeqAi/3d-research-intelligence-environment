"""Liveness and readiness endpoints."""

from typing import Literal

from fastapi import APIRouter, Response, status
from pydantic import BaseModel, Field

from app import __version__
from app.api.dependencies import ReadinessDep, SettingsDep

router = APIRouter(prefix="/health", tags=["system"])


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
def get_health(settings: SettingsDep) -> HealthResponse:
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
def get_readiness(readiness: ReadinessDep, response: Response) -> ReadinessResponse:
    report = readiness.run()
    if not report.ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return ReadinessResponse(
        status="ready" if report.ready else "not_ready",
        checks={name: "ok" if ok else "unavailable" for name, ok in report.checks.items()},
    )
