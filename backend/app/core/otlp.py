"""Where telemetry is sent, and what identifies its sender. Shared by logs, traces and metrics."""

import os
import socket

from opentelemetry.sdk.resources import Resource

from app import __version__
from app.core.config import Settings


def service_resource(settings: Settings) -> Resource:
    """Who sends the telemetry. The instance is the same text as the worker id, so a process in
    a dashboard can be matched with the leases it holds."""
    return Resource.create(
        {
            "service.name": settings.service_name,
            "service.version": __version__,
            "service.instance.id": process_id(),
            "deployment.environment.name": settings.environment,
        }
    )


def process_id() -> str:
    return f"{socket.gethostname()}:{os.getpid()}"


def export_endpoint(settings: Settings) -> str | None:
    """The collector's address, or None when nothing may leave this process."""
    endpoint = settings.otel_exporter_otlp_endpoint
    if not endpoint or settings.otel_sdk_disabled:
        return None
    return endpoint.rstrip("/")
