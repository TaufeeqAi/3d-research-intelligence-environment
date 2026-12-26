"""Integration tests run against a real PostgreSQL test database.

Start it with ``pnpm services:up`` (see infrastructure/compose.yaml); the init script creates
the ``research_test`` database and the least-privilege ``research_app`` role. Tests are skipped
when RESEARCH_TEST_DATABASE_URL is not configured.

Tests do not clean up after each other. Every test provisions its own tenant, and tenant
isolation (the thing under test) keeps them apart. The database is emptied once per run.

Two connections are used on purpose. ``owner_engine`` owns the schema and is exempt from
row-level security: it stands in for migrations and operator tooling. ``app_engine`` is the
role the API runs as, and is the one whose limits the security tests probe.
"""

import hashlib
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import Connection, Engine, create_engine, text

from app.core.config import Settings
from app.domain.vocabulary import Role
from app.infrastructure.postgres.provisioning import add_user, provision_tenant
from app.main import create_app
from tests.support.limits import OUT_OF_THE_WAY

BACKEND_DIR = Path(__file__).resolve().parents[2]


class TestDatabaseSettings(BaseSettings):
    __test__ = False  # not a test class

    model_config = SettingsConfigDict(
        env_prefix="RESEARCH_TEST_",
        env_file=(BACKEND_DIR / ".env", BACKEND_DIR.parent / ".env"),
        extra="ignore",
    )

    database_url: str | None = None
    app_database_url: str | None = None


def pytest_collection_modifyitems(items: list[pytest.Item]) -> None:
    for item in items:
        if "tests/integration" in item.nodeid.replace("\\", "/"):
            item.add_marker(pytest.mark.integration)


def _alembic_config(database_url: str) -> Config:
    config = Config(str(BACKEND_DIR / "alembic.ini"))
    config.set_main_option("script_location", str(BACKEND_DIR / "migrations"))
    config.set_main_option("sqlalchemy.url", database_url.replace("%", "%%"))
    config.attributes["configure_logger"] = False
    return config


@pytest.fixture(scope="session")
def test_database() -> TestDatabaseSettings:
    settings = TestDatabaseSettings()
    if not settings.database_url or not settings.app_database_url:
        pytest.skip("RESEARCH_TEST_DATABASE_URL and RESEARCH_TEST_APP_DATABASE_URL are not set")
    return settings


@pytest.fixture
def alembic_config(test_database: TestDatabaseSettings) -> Config:
    assert test_database.database_url is not None
    return _alembic_config(test_database.database_url)


@pytest.fixture(scope="session")
def owner_engine(test_database: TestDatabaseSettings) -> Iterator[Engine]:
    assert test_database.database_url is not None
    command.upgrade(_alembic_config(test_database.database_url), "head")
    engine = create_engine(test_database.database_url)
    # Waiting for a disk flush on every commit dominates the run time and buys nothing here:
    # the test database is disposable. Applies to sessions opened after this statement.
    with engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        database = connection.execute(text("SELECT current_database()")).scalar_one()
        connection.execute(text(f'ALTER DATABASE "{database}" SET synchronous_commit TO off'))
        # Every tenant-owned table references tenants, so one statement empties them all. The
        # record of a deletion references nothing, because it outlives what it names.
        connection.execute(text("TRUNCATE tenants, deletion_requests CASCADE"))
    engine.dispose()
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def app_engine(test_database: TestDatabaseSettings, owner_engine: Engine) -> Iterator[Engine]:
    assert test_database.app_database_url is not None
    engine = create_engine(test_database.app_database_url)
    yield engine
    engine.dispose()


@pytest.fixture(scope="session")
def object_root(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Object storage of the test run: uploaded files and pipeline artifacts."""
    return tmp_path_factory.mktemp("objects")


@pytest.fixture(scope="session")
def client(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Iterator[TestClient]:
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=test_database.app_database_url,
        storage_backend="filesystem",
        storage_path=str(object_root),
        upload_max_bytes=2 * 1024 * 1024,
        # The search index lives inside the test process; nothing else needs to be running.
        vector_backend="memory",
        **OUT_OF_THE_WAY,
    )
    with TestClient(create_app(settings)) as test_client:
        yield test_client


def as_tenant(connection: Connection, tenant_id: UUID) -> None:
    """What the application does at the start of every unit of work."""
    connection.execute(
        text("SELECT set_config('app.tenant_id', :tenant_id, true)"), {"tenant_id": str(tenant_id)}
    )


def sha256_of(label: str) -> str:
    return hashlib.sha256(label.encode()).hexdigest()


class Api:
    """The API as seen by one signed-in user."""

    def __init__(self, client: TestClient, subject: str) -> None:
        self._client = client
        self.subject = subject
        self._headers = {"X-Dev-Subject": subject}

    @property
    def headers(self) -> dict[str, str]:
        """What the caller proves who they are with."""
        return dict(self._headers)

    def request(self, method: str, path: str, json: Any = None) -> Response:
        return self._client.request(method, f"/api/v1{path}", json=json, headers=self._headers)

    def get(self, path: str, expected: int = 200) -> Any:
        return self._checked(self.request("GET", path), expected)

    def post(self, path: str, json: Any, expected: int = 201) -> Any:
        return self._checked(self.request("POST", path, json), expected)

    def put(self, path: str, expected: int = 204) -> None:
        self._checked(self.request("PUT", path), expected)

    def upload(self, path: str, data: bytes, expected: int = 201, **form: str) -> Any:
        response = self._client.post(
            f"/api/v1{path}",
            files={"file": ("paper.pdf", data, "application/pdf")},
            data=form,
            headers=self._headers,
        )
        return self._checked(response, expected)

    @staticmethod
    def _checked(response: Response, expected: int) -> Any:
        assert response.status_code == expected, response.text
        return response.json() if response.content else None


@dataclass(frozen=True)
class Lab:
    """A tenant with one organization, one workspace and a user for every role."""

    slug: str
    tenant_id: UUID
    organization_id: UUID
    workspace_id: UUID
    admin: Api
    researcher: Api
    reviewer: Api
    viewer: Api

    @property
    def base(self) -> str:
        return f"/workspaces/{self.workspace_id}"

    # The steps below are the whole exit gate of the canonical data platform, with no model
    # anywhere: a publication, one version of it, a parse run, an evidence span and a claim.
    def paper(self, title: str = "Example Video Predictor", **fields: Any) -> dict[str, Any]:
        body = {"title": title, "publication_type": "preprint", **fields}
        return self.researcher.post(f"{self.base}/papers", body)  # type: ignore[no-any-return]

    def version(self, paper_id: str, label: str = "arXiv v1", **fields: Any) -> dict[str, Any]:
        body = {
            "version_label": label,
            "source": "arxiv",
            "version_kind": "preprint",
            "sha256": sha256_of(f"{paper_id}:{label}"),
            "byte_size": 1_234_567,
            "page_count": 12,
            **fields,
        }
        return self.researcher.post(  # type: ignore[no-any-return]
            f"{self.base}/papers/{paper_id}/versions", body
        )

    def parse_run(self, version_id: str) -> dict[str, Any]:
        return self.researcher.post(  # type: ignore[no-any-return]
            f"{self.base}/paper-versions/{version_id}/parse-runs",
            {"parser_name": "manual-transcription", "parser_version": "1.0"},
        )

    def span(self, parse_run_id: str, text: str = "reaches an FVD of 87.5") -> dict[str, Any]:
        return self.researcher.post(  # type: ignore[no-any-return]
            f"{self.base}/parse-runs/{parse_run_id}/spans",
            {
                "span_kind": "text",
                "page_start": 7,
                "page_end": 7,
                "char_start": 100,
                "char_end": 100 + len(text),
                "exact_text": text,
                "bounding_boxes": [{"page": 7, "x0": 72, "y0": 300, "x1": 320, "y1": 312}],
            },
        )

    def claim(self, version_id: str, span_ids: list[str], **fields: Any) -> dict[str, Any]:
        body = {
            "claim_type": "empirical_finding",
            "proposition": "Example Video Predictor reaches an FVD of 87.5 on robot pushing.",
            "epistemic_status": "measured",
            "paper_version_id": version_id,
            "evidence": [{"evidence_span_id": span_id} for span_id in span_ids],
            **fields,
        }
        return self.researcher.post(f"{self.base}/claims", body)  # type: ignore[no-any-return]

    def evidenced_claim(self) -> tuple[dict[str, Any], dict[str, Any]]:
        """A proposed claim with one unverified supporting span. Returns (claim, span)."""
        version = self.version(self.paper()["id"])
        span = self.span(self.parse_run(version["id"])["id"])
        return self.claim(version["id"], [span["id"]]), span

    def accepted_claim(self) -> dict[str, Any]:
        claim, _ = self.evidenced_claim()
        path = f"{self.base}/claims/{claim['id']}"
        link_id = claim["evidence"][0]["id"]
        self.reviewer.post(f"{path}/evidence/{link_id}/decision", {"confirmed": True}, 200)
        return self.reviewer.post(  # type: ignore[no-any-return]
            f"{path}/reviews", {"to_status": "human_verified"}, 200
        )


def _lab(client: TestClient, owner_engine: Engine, name: str) -> Lab:
    slug = f"{name}-{uuid4().hex[:10]}"
    created = provision_tenant(
        owner_engine,
        name=f"{name.title()} Lab",
        slug=slug,
        organization_name=f"{name.title()} Lab",
        admin_subject=f"{slug}-admin",
        admin_display_name=f"{name.title()} Admin",
    )
    for role in (Role.RESEARCHER, Role.REVIEWER, Role.VIEWER):
        add_user(
            owner_engine,
            tenant_id=created.tenant_id,
            organization_id=created.organization_id,
            subject=f"{slug}-{role.value}",
            display_name=f"{name.title()} {role.value.title()}",
            role=role,
        )
    admin = Api(client, f"{slug}-admin")
    workspace = admin.post(
        "/workspaces", {"organization_id": str(created.organization_id), "name": "World models"}
    )
    return Lab(
        slug=slug,
        tenant_id=created.tenant_id,
        organization_id=created.organization_id,
        workspace_id=UUID(workspace["id"]),
        admin=admin,
        researcher=Api(client, f"{slug}-researcher"),
        reviewer=Api(client, f"{slug}-reviewer"),
        viewer=Api(client, f"{slug}-viewer"),
    )


@pytest.fixture
def alpha(client: TestClient, owner_engine: Engine) -> Lab:
    return _lab(client, owner_engine, "alpha")


@pytest.fixture
def beta(client: TestClient, owner_engine: Engine) -> Lab:
    return _lab(client, owner_engine, "beta")
