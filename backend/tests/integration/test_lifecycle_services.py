"""Exports and deletions against a real object store and a real Qdrant server (ADR-031).

The other tests use the file system and an in-memory index. These show that the S3 and Qdrant
adapters do the same. They run when both services are named, for example with the development
services of infrastructure/compose.yaml:

    RESEARCH_TEST_S3_ENDPOINT_URL=http://127.0.0.1:9000
    RESEARCH_TEST_S3_ACCESS_KEY=...  RESEARCH_TEST_S3_SECRET_KEY=...
    RESEARCH_TEST_QDRANT_URL=http://127.0.0.1:6333

They use a bucket and collections of their own, with a random name, and remove them afterwards.
"""

import hashlib
import io
import os
import time
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import boto3
import pytest
from botocore.config import Config
from qdrant_client import QdrantClient
from sqlalchemy import Engine

from app.application.lifecycle.runner import DeletionRunner, RunnerSettings
from app.domain.common.errors import NotFoundError, UnavailableError
from app.domain.lifecycle.models import LedgerEntry, LifecycleTarget
from app.domain.retrieval.models import IndexScope
from app.domain.vocabulary import DeletionState, DeletionStep
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.retrieval.embedding import HashingEmbedder
from app.infrastructure.retrieval.qdrant import QdrantChunkIndex
from app.infrastructure.storage.ledger import StoredDeletionLedger
from app.infrastructure.storage.s3 import S3BlobStore
from tests.integration.conftest import TestDatabaseSettings, _lab
from tests.integration.lifecycle_lab import lifecycle_client, work
from tests.integration.test_deletion_recovery import Rig


@dataclass(frozen=True)
class Services:
    s3: dict[str, str]
    qdrant_url: str
    # The bucket.
    name: str

    @property
    def index_prefix(self) -> str:
        """The start of the names of the collections, which allow no hyphens."""
        return self.name.replace("-", "_")

    def store(self, **changes: Any) -> S3BlobStore:
        values: dict[str, Any] = {
            "bucket": self.name,
            "endpoint_url": self.s3["endpoint_url"],
            "access_key": self.s3["access_key"],
            "secret_key": self.s3["secret_key"],
        }
        return S3BlobStore(**(values | changes))

    def index(self, collection: str, url: str | None = None) -> QdrantChunkIndex:
        identity = HashingEmbedder().identity
        return QdrantChunkIndex(
            QdrantClient(url=url or self.qdrant_url, timeout=180, check_compatibility=False),
            collection=collection,
            embedding_key=identity.key,
            dimensions=identity.dimensions,
            payload_indexes=False,
        )


@pytest.fixture(scope="module")
def services() -> Iterator[Services]:
    names = ("S3_ENDPOINT_URL", "S3_ACCESS_KEY", "S3_SECRET_KEY", "QDRANT_URL")
    values = {name: os.environ.get(f"RESEARCH_TEST_{name}") for name in names}
    if not all(values.values()):
        pytest.skip("RESEARCH_TEST_S3_* and RESEARCH_TEST_QDRANT_URL are not set")
    found = {name.removeprefix("S3_").lower(): str(value) for name, value in values.items()}
    made = Services(found, found["qdrant_url"], f"lifecycle-test-{uuid4().hex[:12]}")
    client = boto3.client(
        "s3",
        endpoint_url=found["endpoint_url"],
        aws_access_key_id=found["access_key"],
        aws_secret_access_key=found["secret_key"],
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )
    client.create_bucket(Bucket=made.name)
    try:
        yield made
    finally:
        while listed := client.list_objects_v2(Bucket=made.name).get("Contents", []):
            client.delete_objects(
                Bucket=made.name, Delete={"Objects": [{"Key": item["Key"]} for item in listed]}
            )
        client.delete_bucket(Bucket=made.name)
        qdrant = QdrantClient(url=made.qdrant_url, timeout=180, check_compatibility=False)
        for collection in qdrant.get_collections().collections:
            if collection.name.startswith(made.index_prefix):
                qdrant.delete_collection(collection.name)


@pytest.fixture(scope="module")
def real(
    services: Services,
    test_database: TestDatabaseSettings,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
) -> Iterator[Rig]:
    """The whole application on the real services."""
    for client in lifecycle_client(
        test_database,
        object_root,
        storage_backend="s3",
        s3_bucket=services.name,
        s3_endpoint_url=services.s3["endpoint_url"],
        s3_access_key=services.s3["access_key"],
        s3_secret_key=services.s3["secret_key"],
        vector_backend="qdrant",
        qdrant_url=services.qdrant_url,
        qdrant_timeout_seconds=180,
        index_prefix=services.index_prefix,
    ):
        lab = _lab(client, owner_engine, "real")
        objects: Any = services.store()
        yield Rig(client, owner_engine, PostgresUnitOfWorkFactory(app_engine), objects, lab)


def test_a_workspace_is_deleted_from_the_real_stores_and_its_neighbour_stays(
    services: Services, real: Rig
) -> None:
    lab = real.lab
    neighbour = f"tenants/{lab.tenant_id}/workspaces/{lab.workspace_id}/papers/kept.pdf"
    real.objects.put(neighbour, b"kept", "application/pdf")
    beside = IndexScope(lab.tenant_id, lab.workspace_id)
    real.index.upsert(beside, [real.point(uuid4()) for _ in range(2)])
    workspace, request = real.workspace()
    # Points an earlier embedding model left in a collection nothing reads any more.
    earlier = services.index(f"{services.index_prefix}_chunks_earlier")
    earlier.upsert(IndexScope(lab.tenant_id, workspace), [real.point(uuid4())])
    # A server with a slow disk accepts points before one can count them.
    deadline = time.monotonic() + 300
    while real.index.count(lab.tenant_id, workspace) < 4 and time.monotonic() < deadline:
        time.sleep(1)

    work(real.client)

    assert real.left_of(workspace) == {}
    [done] = [d for d in lab.admin.get("/deletions")["items"] if d["id"] == str(request)]
    assert (done["state"], done["files_removed"], done["index_points_removed"]) == (
        "completed", 3, 4,
    )  # fmt: skip
    assert real.objects.get(neighbour) == b"kept"
    assert real.index.count(lab.tenant_id, lab.workspace_id) == 2
    assert real.index.count(uuid4(), None) == 0
    entry = real.ledger.read(request)
    assert entry is not None
    assert entry.state is DeletionState.COMPLETED


def test_an_export_is_stored_downloaded_and_deleted_at_its_end(real: Rig) -> None:
    lab: Any = real.lab
    lab.paper(title="In the export")
    export = lab.admin.post(f"{lab.base}/exports", None, 202)["id"]
    work(real.client)
    path = f"{lab.base}/exports/{export}"
    ready = lab.admin.get(path)
    assert ready["state"] == "ready"
    response = real.client.get(f"/api/v1{path}/content", headers=lab.admin._headers)
    assert hashlib.sha256(response.content).hexdigest() == ready["sha256"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert b"In the export" in archive.read("records/papers.jsonl")
    key = f"tenants/{lab.tenant_id}/workspaces/{lab.workspace_id}/exports/{export}.zip"
    assert real.objects.exists(key)
    real.objects.delete(key)
    real.objects.delete(key)
    with pytest.raises(NotFoundError), real.objects.open(key):
        pass


def test_the_s3_store_uploads_in_parts_and_deletes_in_rounds(
    services: Services, tmp_path: Path
) -> None:
    store = services.store()
    target = LifecycleTarget.of(uuid4(), uuid4())
    source = tmp_path / "large.bin"
    source.write_bytes(os.urandom(1024) * 1024 * 20)
    calls: list[None] = []
    large = f"{target.files_prefix}large.bin"
    store.put_file(large, source, "application/zip", lambda: calls.append(None))
    # It reports while the bytes go out, so that a long upload can keep its lease.
    assert len(calls) > 2
    digest = hashlib.sha256()
    with store.open(large) as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    assert digest.hexdigest() == hashlib.sha256(source.read_bytes()).hexdigest()

    for number in range(6):
        store.put(f"{target.files_prefix}papers/{number}.pdf", b"x", "application/pdf")
    assert [store.delete_prefix(target.files_prefix, 5) for _ in range(3)] == [5, 2, 0]
    assert not store.has_prefix(target.files_prefix)


def test_a_deletion_can_come_before_the_first_upload(services: Services) -> None:
    """The bucket is made on first use, and that can be a deletion as well as an upload."""
    store = services.store(bucket=f"{services.name}-new", create_bucket=True)
    target = LifecycleTarget.of(uuid4(), uuid4())
    try:
        assert store.delete_prefix(target.files_prefix, 5) == 0
        assert not store.has_prefix(target.files_prefix)
        assert list(store.ledger_keys()) == []
    finally:
        store._client.delete_bucket(Bucket=f"{services.name}-new")


def test_an_unreachable_service_leaves_the_deletion_waiting(
    services: Services, real: Rig, app_engine: Engine
) -> None:
    """With the real clients: what they raise is understood, and the next attempt succeeds."""
    nowhere = "http://127.0.0.1:9"
    workspace, request = real.workspace()
    units = PostgresUnitOfWorkFactory(app_engine)
    for objects, index, step in (
        (services.store(endpoint_url=nowhere), real.index, DeletionStep.FILES),
        (services.store(), services.index(f"{services.index_prefix}_chunks_x", nowhere),
         DeletionStep.VECTORS),
    ):  # fmt: skip
        runner = DeletionRunner(
            units, objects, index, StoredDeletionLedger(services.store()),
            settings=RunnerSettings(retry_delay=timedelta(0)),
        )  # fmt: skip
        with units.begin(real.lab.tenant_id) as uow:
            assert uow.lifecycle.lease_deletion(request, "worker", timedelta(minutes=5))
        waiting = runner.run(real.lab.tenant_id, request, "worker")
        assert waiting is not None
        assert (waiting.state, waiting.step) == (DeletionState.RUNNING, step)
        assert waiting.last_error is not None
        assert waiting.last_error.startswith("UnavailableError: ")
    work(real.client)
    assert real.left_of(workspace) == {}


def test_the_ledger_is_listed_from_the_bucket(services: Services) -> None:
    store = services.store()
    ledger = StoredDeletionLedger(store)
    written: set[UUID] = set()
    with pytest.raises(UnavailableError):
        list(StoredDeletionLedger(services.store(bucket=f"{services.name}-none")).entries())
    for _ in range(3):
        target, now = LifecycleTarget.of(uuid4()), datetime.now(UTC)
        entry = LedgerEntry(uuid4(), target, DeletionState.RUNNING, now)
        ledger.write(entry)
        written.add(entry.request_id)
    assert written <= {entry.request_id for entry in ledger.entries()}
