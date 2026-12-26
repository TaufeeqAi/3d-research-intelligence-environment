"""Attacks on the chunk index with identifiers that belong to somebody else (SEC-TI-3).

The index is one collection for every tenant, so nothing but the adapter's own filter keeps
them apart. Each test gives one method the identifiers of another scope, as a bug or a forged
job would, and checks that nothing of that scope is returned, changed or removed.
"""

import inspect
from collections.abc import Callable
from dataclasses import replace
from typing import Any
from uuid import UUID, uuid4

import pytest
from qdrant_client import QdrantClient, models

from app.application.ports import ChunkIndex
from app.domain.common.errors import InvariantViolationError, UnavailableError
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import (
    IndexFilter,
    IndexPoint,
    IndexQuery,
    IndexScope,
    RetrievalMode,
)
from app.domain.vocabulary import ChunkType, SectionKind
from app.infrastructure.retrieval.embedding import HashingEmbedder
from app.infrastructure.retrieval.qdrant import QdrantChunkIndex

COLLECTION = "isolation_chunks"
EMBEDDER = HashingEmbedder(64)
SPARSE = Bm25Encoder()
SECRET = "WorldSim achieves an FVD of 94.1 on Kinetics-600."

TENANT, WORKSPACE = uuid4(), uuid4()
OURS = IndexScope(TENANT, WORKSPACE)
# Every way in which a scope can be somebody else's: one identifier right, or none.
OTHERS = [
    pytest.param(IndexScope(TENANT, uuid4()), id="another workspace of the same tenant"),
    pytest.param(IndexScope(uuid4(), WORKSPACE), id="our workspace id under another tenant"),
    pytest.param(IndexScope(uuid4(), uuid4()), id="another tenant"),
]


def _point(text: str, **given: Any) -> IndexPoint:
    point = IndexPoint(
        chunk_id=uuid4(),
        paper_id=uuid4(),
        paper_version_id=uuid4(),
        parse_run_id=uuid4(),
        chunk_type=ChunkType.TEXT,
        section_kind=SectionKind.RESULTS,
        page_start=1,
        page_end=1,
        content_hash="0" * 64,
        chunker_version="test",
        projection_version=1,
        dense=EMBEDDER.embed_query(text),
        sparse=SPARSE.document(text),
    )
    return replace(point, **given)


def _everything(client: QdrantClient) -> dict[str, tuple[dict[str, Any], Any]]:
    """Every point as it is stored, read without the adapter."""
    records, _ = client.scroll(COLLECTION, limit=100, with_payload=True, with_vectors=True)
    return {str(record.id): (dict(record.payload or {}), record.vector) for record in records}


@pytest.fixture
def client() -> QdrantClient:
    return QdrantClient(":memory:")


@pytest.fixture
def index(client: QdrantClient) -> QdrantChunkIndex:
    return QdrantChunkIndex(
        client,
        collection=COLLECTION,
        embedding_key=EMBEDDER.identity.key,
        dimensions=64,
        payload_indexes=False,
    )


@pytest.fixture
def ours(index: QdrantChunkIndex) -> IndexPoint:
    point = _point(SECRET)
    index.upsert(OURS, [point])
    return point


def _search(index: QdrantChunkIndex, scope: IndexScope, ours: IndexPoint) -> object:
    """The question that finds our chunk best, narrowed to our own paper and version."""
    return [
        hit
        for mode in RetrievalMode
        for hit in index.search(
            scope,
            IndexQuery(
                mode=mode,
                limit=10,
                dense=ours.dense,
                sparse=SPARSE.query(SECRET),
                where=IndexFilter(
                    paper_ids=frozenset({ours.paper_id}),
                    paper_version_ids=frozenset({ours.paper_version_id}),
                ),
            ),
        )
    ]


READS: dict[str, Callable[[QdrantChunkIndex, IndexScope, IndexPoint], object]] = {
    "search": _search,
    "chunk_ids": lambda index, scope, ours: (
        index.chunk_ids(scope) | index.chunk_ids(scope, ours.paper_version_id)
    ),
    "paper_vectors": lambda index, scope, ours: index.paper_vectors(scope, [ours.paper_version_id]),
    "count": lambda index, scope, ours: index.count(scope.tenant_id, scope.workspace_id),
}
WRITES = {"upsert", "delete", "purge"}
WITHOUT_RECORDS = {"collection", "reachable", "ensure"}


def test_every_method_of_the_index_is_attacked_here() -> None:
    """A new method of the port must be added to one of the three groups, and tested."""
    methods = {name for name, _ in inspect.getmembers(ChunkIndex) if not name.startswith("_")}
    assert methods == READS.keys() | WRITES | WITHOUT_RECORDS


@pytest.mark.parametrize("scope", OTHERS)
@pytest.mark.parametrize("method", READS)
def test_a_read_with_the_identifiers_of_another_scope_finds_nothing(
    index: QdrantChunkIndex, ours: IndexPoint, method: str, scope: IndexScope
) -> None:
    assert READS[method](index, OURS, ours), "the read must find the record for its owner"
    assert not READS[method](index, scope, ours)


@pytest.mark.parametrize("scope", OTHERS)
def test_a_delete_with_the_identifiers_of_another_scope_removes_nothing(
    index: QdrantChunkIndex, client: QdrantClient, ours: IndexPoint, scope: IndexScope
) -> None:
    before = _everything(client)
    index.delete(scope, [ours.chunk_id])
    assert _everything(client) == before


@pytest.mark.parametrize("scope", OTHERS)
def test_a_write_with_the_chunk_id_of_another_scope_takes_nothing_over(
    index: QdrantChunkIndex, client: QdrantClient, ours: IndexPoint, scope: IndexScope
) -> None:
    """The point's identifier is made from the chunk's alone, so the two would be one point."""
    before = _everything(client)
    with pytest.raises(InvariantViolationError, match="another workspace") as refused:
        index.upsert(scope, [_point("Our vaccine is safe.", chunk_id=ours.chunk_id)])

    assert _everything(client) == before
    assert index.chunk_ids(OURS) == {ours.chunk_id}
    assert index.chunk_ids(scope) == set()
    for hidden in (OURS.tenant_id, ours.paper_id, ours.paper_version_id):
        assert str(hidden) not in str(refused.value)


def test_a_refused_point_does_not_stop_the_owner_from_writing_it_again(
    index: QdrantChunkIndex, ours: IndexPoint
) -> None:
    with pytest.raises(InvariantViolationError):
        index.upsert(IndexScope(uuid4(), uuid4()), [ours, _point("Another chunk.")])

    index.upsert(OURS, [replace(ours, projection_version=2), replace(ours, projection_version=3)])

    assert index.chunk_ids(OURS) == {ours.chunk_id}


def test_the_payload_takes_tenant_and_workspace_from_the_scope(
    index: QdrantChunkIndex, client: QdrantClient, ours: IndexPoint
) -> None:
    """A point cannot say whose it is, and it holds no text that a wrong filter could show."""
    ((payload, _),) = _everything(client).values()
    assert (payload["tenant_id"], payload["workspace_id"]) == (str(TENANT), str(WORKSPACE))
    assert not {"tenant_id", "workspace_id"} & set(IndexPoint.__dataclass_fields__)
    assert SECRET not in str(payload)
    assert UUID(payload["chunk_id"]) == ours.chunk_id


@pytest.mark.parametrize("empty", ["paper_ids", "paper_version_ids"])
def test_a_filter_that_allows_nothing_finds_nothing(
    index: QdrantChunkIndex, ours: IndexPoint, empty: str
) -> None:
    """A caller who may see no paper sends an empty list; it must not mean "no filter"."""
    nothing: frozenset[UUID] = frozenset()
    where = (
        IndexFilter(paper_ids=nothing)
        if empty == "paper_ids"
        else IndexFilter(paper_version_ids=nothing)
    )
    query = IndexQuery(mode=RetrievalMode.DENSE, limit=10, dense=ours.dense, where=where)
    assert index.search(OURS, query) == []


@pytest.mark.parametrize("scope", OTHERS)
def test_a_purge_for_another_scope_leaves_our_points(
    index: QdrantChunkIndex, client: QdrantClient, ours: IndexPoint, scope: IndexScope
) -> None:
    before = _everything(client)
    assert index.purge(scope.tenant_id, scope.workspace_id) == 0
    if scope.tenant_id != TENANT:
        assert index.purge(scope.tenant_id, None) == 0
    assert _everything(client) == before


class _SlowServer:
    """Answers a write while it is still in the queue, as a server with a slow disk does."""

    def __init__(self, client: QdrantClient) -> None:
        self._client = client

    def __getattr__(self, name: str) -> Callable[..., Any]:
        action: Callable[..., Any] = getattr(self._client, name)
        return action

    def upsert(self, *_: Any, **__: Any) -> models.UpdateResult:
        return models.UpdateResult(operation_id=1, status=models.UpdateStatus.ACKNOWLEDGED)


def test_a_write_that_is_still_waiting_is_not_blamed_on_another_workspace() -> None:
    """It is tried again later; an invariant violation would fail the paper for good."""
    server: Any = _SlowServer(QdrantClient(":memory:"))
    index = QdrantChunkIndex(
        server,
        collection=COLLECTION,
        embedding_key=EMBEDDER.identity.key,
        dimensions=64,
        payload_indexes=False,
    )
    with pytest.raises(UnavailableError):
        index.upsert(OURS, [_point(SECRET)])
