"""Emptying the search index for a deleted workspace or tenant (ADR-031)."""

from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient, models

from app.domain.common.errors import UnavailableError
from app.domain.retrieval.models import IndexPoint, IndexScope, SparseVector
from app.domain.vocabulary import ChunkType
from app.infrastructure.retrieval.qdrant import QdrantChunkIndex

TENANT, WORKSPACE = uuid4(), uuid4()


@pytest.fixture
def client() -> Iterator[QdrantClient]:
    client = QdrantClient(":memory:")
    yield client
    client.close()


def _index(client: QdrantClient, collection: str) -> QdrantChunkIndex:
    return QdrantChunkIndex(
        client, collection=collection, embedding_key="test", dimensions=2, payload_indexes=False
    )


def _fill(index: QdrantChunkIndex, tenant: UUID, workspace: UUID, count: int) -> None:
    index.upsert(
        IndexScope(tenant, workspace),
        [
            IndexPoint(
                chunk_id=uuid4(),
                paper_id=uuid4(),
                paper_version_id=uuid4(),
                parse_run_id=uuid4(),
                chunk_type=ChunkType.TEXT,
                section_kind=None,
                page_start=1,
                page_end=1,
                content_hash="0" * 64,
                chunker_version="test",
                projection_version=1,
                dense=(1.0, 0.0),
                sparse=SparseVector(indices=(1,), values=(1.0,)),
            )
            for _ in range(count)
        ],
    )


def test_a_purge_empties_every_collection_of_the_deployment_for_its_owner_only(
    client: QdrantClient,
) -> None:
    index, earlier = _index(client, "ours_chunks_a"), _index(client, "ours_chunks_b")
    elsewhere = _index(client, "theirs_chunks_a")
    for one in (index, earlier, elsewhere):
        _fill(one, TENANT, WORKSPACE, 2)
    beside, other_tenant = uuid4(), uuid4()
    _fill(index, TENANT, beside, 1)
    _fill(index, other_tenant, WORKSPACE, 1)

    assert index.purge(TENANT, WORKSPACE) == 4
    assert index.purge(TENANT, WORKSPACE) == 0
    assert index.count(TENANT, None) == 1
    assert index.purge(TENANT, None) == 1
    assert index.count(other_tenant, WORKSPACE) == 1
    # Another deployment on the same server.
    assert elsewhere.count(TENANT, WORKSPACE) == 2


class _Server:
    """Answers like a server whose disk is slow: writes wait in a queue."""

    def __init__(self, client: QdrantClient, status: models.UpdateStatus) -> None:
        self._client, self.status = client, status
        self.deletes = 0

    def __getattr__(self, name: str) -> Callable[..., Any]:
        action: Callable[..., Any] = getattr(self._client, name)
        return action

    def count(self, *_: Any, **__: Any) -> Any:
        return SimpleNamespace(count=0)

    def delete(self, *_: Any, **__: Any) -> models.UpdateResult:
        self.deletes += 1
        return models.UpdateResult(operation_id=1, status=self.status)


@pytest.mark.parametrize(
    "status", [models.UpdateStatus.ACKNOWLEDGED, models.UpdateStatus.WAIT_TIMEOUT]
)
def test_points_that_wait_in_the_server_s_queue_are_not_taken_for_gone(
    client: QdrantClient, status: models.UpdateStatus
) -> None:
    server: Any = _Server(client, status)
    index = _index(server, "ours_chunks_a")
    index.ensure()

    with pytest.raises(UnavailableError):
        index.purge(TENANT, WORKSPACE)

    # Counting nothing is no reason to skip the delete.
    server.status = models.UpdateStatus.COMPLETED
    assert index.purge(TENANT, WORKSPACE) == 0
    assert server.deletes == 2
