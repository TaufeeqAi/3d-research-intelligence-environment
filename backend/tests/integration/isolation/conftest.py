"""The four workspaces of the isolation tests. Built once: they are only read, or attacked."""

import os
from collections.abc import Iterator, Mapping
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from app.application.ai.service import AiSettingsService
from app.composition import server_choices
from app.core.config import Settings
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.secrets.cipher import EnvelopeCipher
from tests.integration.isolation.world import World, build_worlds, new_organization
from tests.integration.lifecycle_lab import work
from tests.integration.test_ai_settings import FakeGateway
from tests.integration.test_retrieval import run_worker


@pytest.fixture(scope="package")
def worlds(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Iterator[Mapping[str, World]]:
    # Provider keys can be stored: a master key of this run, and a provider that is not called.
    state = client.app.state  # type: ignore[attr-defined]
    original = state.ai_settings
    state.ai_settings = AiSettingsService(
        PostgresUnitOfWorkFactory(app_engine),
        EnvelopeCipher(os.urandom(32)),
        FakeGateway(),
        server_choices(Settings(_env_file=None, environment="test")),
    )

    def drain() -> None:
        run_worker(client, app_engine, object_root)
        work(client)

    alpha = new_organization(client, owner_engine, "alpha")
    yield build_worlds(
        {
            "alpha": alpha,
            "neighbour": alpha,
            "sister": new_organization(client, owner_engine, "sister", alpha.tenant_id),
            "beta": new_organization(client, owner_engine, "beta"),
        },
        drain,
    )
    state.ai_settings = original


@pytest.fixture(scope="package")
def alpha_world(worlds: Mapping[str, World]) -> World:
    return worlds["alpha"]


@pytest.fixture(scope="package")
def beta_world(worlds: Mapping[str, World]) -> World:
    return worlds["beta"]
