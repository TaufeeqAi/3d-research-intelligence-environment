import os
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.application.system.readiness import ReadinessService
from app.core.config import Settings
from app.main import create_app

# What tests measure is not for the collector of whoever runs them, where it looks like the
# numbers of a real process and sets off alerts.
for _name in [name for name in os.environ if name.startswith("OTEL_")]:
    del os.environ[_name]


class StubProbe:
    def __init__(self, name: str, healthy: bool) -> None:
        self.name = name
        self._healthy = healthy

    def check(self) -> bool:
        return self._healthy


@pytest.fixture
def settings() -> Settings:
    # _env_file=None: unit tests must not depend on a developer's local .env file.
    # The search index stays inside the process: unit tests reach no service either.
    return Settings(
        _env_file=None,
        environment="test",
        log_format="json",
        log_level="WARNING",
        vector_backend="memory",
    )


@pytest.fixture
def app(settings: Settings) -> FastAPI:
    application = create_app(settings)
    # Unit tests never touch a real database.
    application.state.readiness = ReadinessService([StubProbe("database", healthy=True)])
    return application


@pytest.fixture
def client(app: FastAPI) -> Iterator[TestClient]:
    with TestClient(app) as test_client:
        yield test_client
