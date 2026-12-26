"""An installation whose services really go away.

    RESEARCH_TEST_CONTAINERS=1 uv run pytest tests/resilience

These tests start their own PostgreSQL, Qdrant and object storage in containers, run the API and a
worker against them, and kill one service at a time. They need Docker, take minutes, and are
skipped unless asked for; the workflow restore-drill.yml runs them.
"""

import os
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from typing import Any
from uuid import uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from sqlalchemy import create_engine

from app.composition import chunk_index, embedder, object_store
from app.core.config import Settings
from app.domain.common.errors import UnavailableError
from app.domain.retrieval.lexical import Bm25Encoder
from app.infrastructure.postgres.database import Database
from app.main import create_app
from app.worker import Worker, build_worker
from tests.integration.conftest import BACKEND_DIR, Lab, _lab
from tests.support.containers import Service, until

COMPOSE_DIR = BACKEND_DIR.parent / "infrastructure" / "docker" / "postgres"
POSTGRES = "postgres:18.7-alpine"
QDRANT = "qdrant/qdrant:v1.20.3"
OBJECT_STORAGE = "rustfs/rustfs:1.0.7"
# Of containers that exist for the length of a test and listen on this machine only.
PASSWORD = "resilience-test"  # gitleaks:allow


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    wanted = os.environ.get("RESEARCH_TEST_CONTAINERS") == "1"
    for item in items:
        if "tests/resilience" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.containers)
            if not wanted:
                item.add_marker(
                    pytest.mark.skip(
                        reason="starts and stops containers; set RESEARCH_TEST_CONTAINERS=1"
                    )
                )


@dataclass
class Installation:
    postgres: Service
    qdrant: Service
    objects: Service
    settings: Settings
    client: TestClient
    workers: list[tuple[Worker, threading.Thread, Database]] = field(default_factory=list)

    def start_worker(self) -> threading.Thread:
        """A whole worker, as ``python -m app.worker`` builds it, in a thread."""
        database = Database(self.settings.database_url, pool_size=2)
        worker = build_worker(self.settings, database)
        thread = threading.Thread(target=worker.run, name="worker", daemon=True)
        thread.start()
        self.workers.append((worker, thread, database))
        return thread

    def stop_workers(self) -> None:
        for worker, thread, database in self.workers:
            worker.stop()
            thread.join(timeout=60)
            database.dispose()
        self.workers.clear()

    def ready(self) -> dict[str, str]:
        checks: dict[str, str] = self.client.get("/api/v1/health/ready").json()["checks"]
        return checks


def object_storage(*options: str) -> Service:
    return Service(
        OBJECT_STORAGE, 9000,
        environment={"RUSTFS_ACCESS_KEY": "resilience", "RUSTFS_SECRET_KEY": PASSWORD},
        options=options,
    )  # fmt: skip


def s3_settings(service: Service) -> dict[str, Any]:
    return {
        "storage_backend": "s3",
        "s3_endpoint_url": f"http://127.0.0.1:{service.port}",
        "s3_access_key": "resilience",
        "s3_secret_key": PASSWORD,
    }


@pytest.fixture(scope="session")
def services() -> Iterator[tuple[Service, Service, Service]]:
    started: list[Service] = []
    try:
        postgres = Service(
            POSTGRES, 5432,
            environment={
                "POSTGRES_USER": "research_owner",
                "POSTGRES_PASSWORD": PASSWORD,
                "POSTGRES_DB": "research",
                "RESEARCH_APP_DB_PASSWORD": PASSWORD,
            },
            options=(
                "--volume", f"{COMPOSE_DIR / 'init'}:/docker-entrypoint-initdb.d:ro",
                "--volume", f"{COMPOSE_DIR / 'sql'}:/opt/research/sql:ro",
            ),
        )  # fmt: skip
        started.append(postgres)
        # One segment instead of one per processor: a new collection is ready in seconds and not
        # in minutes, and nothing here depends on their number.
        qdrant = Service(
            QDRANT, 6333,
            environment={"QDRANT__STORAGE__OPTIMIZERS__DEFAULT_SEGMENT_NUMBER": "1"},
        )  # fmt: skip
        started.append(qdrant)
        objects = object_storage()
        started.append(objects)
        until("PostgreSQL starts", lambda: _accepts(postgres), 300)
        yield postgres, qdrant, objects
    finally:
        for service in started:
            service.remove()


def _accepts(postgres: Service) -> bool:
    # Over TCP: while the image sets itself up, its server listens on a socket only.
    asked = postgres.run("pg_isready", "-h", "127.0.0.1", "-U", "research_owner", "-d", "research")
    return asked.returncode == 0


@pytest.fixture(scope="session")
def installation(services: tuple[Service, Service, Service]) -> Iterator[Installation]:
    postgres, qdrant, objects = services
    address = f"127.0.0.1:{postgres.port}/research"
    owner_url = f"postgresql+psycopg://research_owner:{PASSWORD}@{address}"
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", owner_url)
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=f"postgresql+psycopg://research_app:{PASSWORD}@{address}",
        migration_database_url=owner_url,
        qdrant_url=f"http://127.0.0.1:{qdrant.port}",
        worker_poll_seconds=0.2,
        **s3_settings(objects),
    )
    with TestClient(create_app(settings), raise_server_exceptions=False) as client:
        running = Installation(postgres, qdrant, objects, settings, client)
        until("the installation is ready", lambda: set(running.ready().values()) == {"ok"}, 300)
        until("the stores take writes", lambda: _takes_writes(settings), 600)
        yield running
        running.stop_workers()


def _takes_writes(settings: Settings) -> bool:
    """A store that has just started answers before it takes writes, and the first use creates
    the search collection, which is slow on a busy machine. These tests are not about either."""
    key = f"tenants/{uuid4()}/first"
    identity = embedder(settings).identity
    try:
        object_store(settings).put(key, b"first", "text/plain")
        chunk_index(settings, identity, Bm25Encoder().version).ensure()
    except UnavailableError:
        return False
    return True


@pytest.fixture
def lab(installation: Installation) -> Iterator[Lab]:
    """A tenant of its own for each test, and every service running before and after it."""
    engine = create_engine(installation.settings.effective_migration_database_url)
    try:
        yield _lab(installation.client, engine, "alpha")
    finally:
        engine.dispose()
        installation.stop_workers()


def temporary_disk(size: str) -> tuple[str, ...]:
    return ("--tmpfs", f"/data:size={size},mode=1777")


__all__ = ["Installation", "object_storage", "s3_settings", "temporary_disk"]
