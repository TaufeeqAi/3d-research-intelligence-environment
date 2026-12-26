"""The chunk index in Qdrant: one dense vector and one BM25 sparse vector per chunk (ADR-007).

Tenant isolation does not depend on the caller. Every search, listing, write and deletion is
built from an :class:`IndexScope`, and the filter this adapter sends always contains the tenant
and the workspace of that scope. A point holds identifiers and locators only; chunk text is read
from PostgreSQL under row-level security, so even a wrong point could not show foreign text.
"""

from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from qdrant_client import QdrantClient, models
from qdrant_client.http.exceptions import ApiException, UnexpectedResponse

from app.domain.common.errors import InvariantViolationError, UnavailableError
from app.domain.retrieval.models import (
    IndexFilter,
    IndexHit,
    IndexPoint,
    IndexQuery,
    IndexScope,
    RetrievalMode,
    SparseVector,
    point_id,
)

DENSE = "dense"
SPARSE = "sparse"
UNREACHABLE = "the search index cannot be reached right now; try again shortly"
_KEYWORD_FIELDS = ("tenant_id", "workspace_id", "paper_id", "paper_version_id", "parse_run_id")
_UPSERT_BATCH = 128
_DELETE_BATCH = 500
_SCROLL_PAGE = 1000


def _match(key: str, value: UUID) -> models.FieldCondition:
    return models.FieldCondition(key=key, match=models.MatchValue(value=str(value)))


def _any(key: str, values: Collection[Any]) -> models.FieldCondition:
    return models.FieldCondition(
        key=key, match=models.MatchAny(any=sorted(str(value) for value in values))
    )


def _sparse(vector: SparseVector) -> models.SparseVector:
    return models.SparseVector(indices=list(vector.indices), values=list(vector.values))


class QdrantChunkIndex:
    def __init__(
        self,
        client: QdrantClient,
        *,
        collection: str,
        embedding_key: str,
        dimensions: int,
        payload_indexes: bool = True,
    ) -> None:
        self._client = client
        self._collection = collection
        self._embedding_key = embedding_key
        self._dimensions = dimensions
        # The embedded client used in tests ignores payload indexes.
        self._payload_indexes = payload_indexes
        self._ready = False

    @property
    def collection(self) -> str:
        return self._collection

    def reachable(self) -> bool:
        try:
            self._client.get_collections()
        except Exception:
            return False
        return True

    # -------------------------------------------------------------------- collection
    def ensure(self) -> None:
        if self._ready:
            return
        try:
            if not self._client.collection_exists(self._collection):
                self._create()
            self._check_dimensions()
            self._index_fields()
        except ApiException as error:
            raise UnavailableError(UNREACHABLE) from error
        self._ready = True

    def _create(self) -> None:
        try:
            self._client.create_collection(
                collection_name=self._collection,
                vectors_config={
                    DENSE: models.VectorParams(
                        size=self._dimensions, distance=models.Distance.COSINE
                    )
                },
                sparse_vectors_config={
                    # The index keeps document frequencies and applies the IDF part of BM25.
                    SPARSE: models.SparseVectorParams(modifier=models.Modifier.IDF)
                },
            )
        except ApiException:
            # Another process created it between the check and the call.
            if not self._client.collection_exists(self._collection):
                raise

    def _index_fields(self) -> None:
        """Create the payload indexes that are missing.

        Looked at every time and not only after creating the collection: creating them takes a
        while, and a process that was stopped or timed out in between leaves a collection that
        works, slowly, without them.
        """
        if not self._payload_indexes:
            return
        present = self._client.get_collection(self._collection).payload_schema
        for field in _KEYWORD_FIELDS:
            if field in present:
                continue
            self._client.create_payload_index(
                self._collection,
                field,
                field_schema=models.KeywordIndexParams(
                    type=models.KeywordIndexType.KEYWORD,
                    # Lets the engine keep each tenant's points together on disk.
                    is_tenant=field == "tenant_id",
                ),
            )

    def _check_dimensions(self) -> None:
        vectors = self._client.get_collection(self._collection).config.params.vectors
        size = vectors[DENSE].size if isinstance(vectors, dict) and DENSE in vectors else None
        if size != self._dimensions:
            raise InvariantViolationError(
                f"the search index '{self._collection}' holds vectors of {size} dimensions, "
                f"but the embedding model produces {self._dimensions}"
            )

    # ------------------------------------------------------------------------ filters
    @staticmethod
    def _filter(scope: IndexScope, where: IndexFilter | None = None) -> models.Filter:
        must: list[models.Condition] = [
            _match("tenant_id", scope.tenant_id),
            _match("workspace_id", scope.workspace_id),
        ]
        if where is not None:
            if where.paper_ids is not None:
                must.append(_any("paper_id", where.paper_ids))
            if where.paper_version_ids is not None:
                must.append(_any("paper_version_id", where.paper_version_ids))
            if where.chunk_types is not None:
                must.append(_any("chunk_type", [kind.value for kind in where.chunk_types]))
            if where.section_kinds is not None:
                must.append(_any("section_kind", [kind.value for kind in where.section_kinds]))
        return models.Filter(must=must)

    @classmethod
    def _among(cls, scope: IndexScope, ids: Collection[Any]) -> models.Filter:
        """The points with these identifiers that are in the scope."""
        scoped = cls._filter(scope)
        return models.Filter(
            must=[
                *(scoped.must if isinstance(scoped.must, list) else []),
                models.HasIdCondition(has_id=list(ids)),
            ]
        )

    def _point_id(self, chunk: UUID) -> str:
        return str(point_id(chunk, self._embedding_key))

    # ------------------------------------------------------------------------- writes
    def upsert(self, scope: IndexScope, points: Sequence[IndexPoint]) -> None:
        self.ensure()
        for start in range(0, len(points), _UPSERT_BATCH):
            batch = [
                models.PointStruct(
                    id=self._point_id(point.chunk_id),
                    vector={DENSE: list(point.dense), SPARSE: _sparse(point.sparse)},
                    payload={
                        "chunk_id": str(point.chunk_id),
                        "tenant_id": str(scope.tenant_id),
                        "workspace_id": str(scope.workspace_id),
                        "paper_id": str(point.paper_id),
                        "paper_version_id": str(point.paper_version_id),
                        "parse_run_id": str(point.parse_run_id),
                        "page_start": point.page_start,
                        "page_end": point.page_end,
                        "section_kind": point.section_kind.value if point.section_kind else None,
                        "chunk_type": point.chunk_type.value,
                        "embedding_model": self._embedding_key,
                        "content_hash": point.content_hash,
                        "chunker_version": point.chunker_version,
                        "projection_version": point.projection_version,
                    },
                )
                for point in points[start : start + _UPSERT_BATCH]
            ]
            result = self._call(
                self._client.upsert,
                self._collection,
                points=batch,
                # A point that exists is replaced only if it is in this scope.
                update_filter=self._filter(scope),
                wait=True,
            )
            # A busy server may answer while the write is still in its queue. The check below
            # would then miss the points and blame another workspace.
            if result.status is not models.UpdateStatus.COMPLETED:
                raise UnavailableError("the search index has not finished writing yet")
            self._check_written(scope, {point.id for point in batch})

    def _check_written(self, scope: IndexScope, ids: set[Any]) -> None:
        """Fail when a point of this batch was left alone because another scope holds it.

        A point's identifier is made from its chunk's identifier alone, so a chunk identifier
        that is not from this workspace could otherwise replace, and so remove, the point of
        the workspace it belongs to. The index skips such a point without an error.
        """
        count = self._call(
            self._client.count,
            self._collection,
            count_filter=self._among(scope, ids),
            exact=True,
        ).count
        if count != len(ids):
            raise InvariantViolationError(
                "the search index holds an entry of another workspace under the identifier of "
                "one of these chunks; nothing of that entry was changed"
            )

    def delete(self, scope: IndexScope, chunk_ids: Collection[UUID]) -> None:
        self.ensure()
        ids = [self._point_id(chunk) for chunk in chunk_ids]
        for start in range(0, len(ids), _DELETE_BATCH):
            # The scope is part of the selector: an identifier alone never deletes a point.
            scoped = self._among(scope, ids[start : start + _DELETE_BATCH])
            self._call(
                self._client.delete,
                self._collection,
                points_selector=models.FilterSelector(filter=scoped),
                wait=True,
            )

    # -------------------------------------------------------------------------- purge
    def _collections(self) -> list[str]:
        """This deployment's collections: the current one, and those of embedding models used
        earlier, which nothing reads any more but which still hold points."""
        family = self._collection.rsplit("_", 1)[0] + "_"
        listed = self._call(self._client.get_collections)
        return sorted(c.name for c in listed.collections if c.name.startswith(family))

    @staticmethod
    def _owner(tenant_id: UUID, workspace_id: UUID | None) -> models.Filter:
        must: list[models.Condition] = [_match("tenant_id", tenant_id)]
        if workspace_id is not None:
            must.append(_match("workspace_id", workspace_id))
        return models.Filter(must=must)

    def _count(self, collection: str, owner: models.Filter) -> int:
        counted = self._call(self._client.count, collection, count_filter=owner, exact=True)
        return int(counted.count)

    def count(self, tenant_id: UUID, workspace_id: UUID | None) -> int:
        """Points of a workspace, or of the whole tenant, in every collection."""
        owner = self._owner(tenant_id, workspace_id)
        return sum(self._count(collection, owner) for collection in self._collections())

    def purge(self, tenant_id: UUID, workspace_id: UUID | None) -> int:
        """Delete the points of a workspace, or of the whole tenant, from every collection;
        how many there were. Calling it again and getting zero shows that none is left.

        A busy server answers a write after a minute although it is still in its queue. A count
        does not see such points. So the delete is sent whatever the count says, and only one
        that was carried out is accepted: writes are applied in order, those before it too."""
        owner = self._owner(tenant_id, workspace_id)
        found = 0
        for collection in self._collections():
            points = self._count(collection, owner)
            result = self._call(
                self._client.delete,
                collection,
                points_selector=models.FilterSelector(filter=owner),
                wait=True,
            )
            if result.status is not models.UpdateStatus.COMPLETED:
                raise UnavailableError("the search index has not finished deleting yet")
            found += points
        return found

    # -------------------------------------------------------------------------- reads
    def chunk_ids(self, scope: IndexScope, paper_version_id: UUID | None = None) -> set[UUID]:
        self.ensure()
        where = (
            IndexFilter(paper_version_ids=frozenset({paper_version_id}))
            if paper_version_id is not None
            else None
        )
        found: set[UUID] = set()
        offset: Any = None
        while True:
            records, offset = self._call(
                self._client.scroll,
                self._collection,
                scroll_filter=self._filter(scope, where),
                limit=_SCROLL_PAGE,
                offset=offset,
                with_payload=["chunk_id"],
                with_vectors=False,
            )
            found.update(UUID(record.payload["chunk_id"]) for record in records)
            if offset is None:
                return found

    def paper_vectors(
        self, scope: IndexScope, paper_version_ids: Collection[UUID]
    ) -> dict[UUID, tuple[float, ...]]:
        if not paper_version_ids:
            return {}
        self.ensure()
        where = IndexFilter(paper_version_ids=frozenset(paper_version_ids))
        sums: dict[UUID, list[float]] = {}
        counts: dict[UUID, int] = {}
        offset: Any = None
        while True:
            records, offset = self._call(
                self._client.scroll,
                self._collection,
                scroll_filter=self._filter(scope, where),
                limit=_SCROLL_PAGE,
                offset=offset,
                with_payload=["paper_version_id"],
                with_vectors=[DENSE],
            )
            for record in records:
                vectors = record.vector if isinstance(record.vector, dict) else {}
                dense = vectors.get(DENSE)
                if not record.payload or not isinstance(dense, list) or not dense:
                    continue
                version = UUID(record.payload["paper_version_id"])
                total = sums.setdefault(version, [0.0] * len(dense))
                for position, value in enumerate(dense):
                    total[position] += float(value)
                counts[version] = counts.get(version, 0) + 1
            if offset is None:
                break
        return {
            version: tuple(value / counts[version] for value in total)
            for version, total in sums.items()
        }

    def search(self, scope: IndexScope, query: IndexQuery) -> list[IndexHit]:
        self.ensure()
        scoped = self._filter(scope, query.where)
        dense = list(query.dense) if query.dense is not None else None
        sparse = _sparse(query.sparse) if query.sparse else None
        mode = query.mode
        if mode is RetrievalMode.HYBRID and sparse is None:
            # A question without index terms has nothing for keyword search to match.
            mode = RetrievalMode.DENSE
        arguments: dict[str, Any]
        if mode is RetrievalMode.KEYWORD:
            if sparse is None:
                return []
            arguments = {"query": sparse, "using": SPARSE}
        elif mode is RetrievalMode.DENSE:
            if dense is None:
                raise ValueError("a dense search needs a query vector")
            arguments = {"query": dense, "using": DENSE}
        else:
            if dense is None:
                raise ValueError("a hybrid search needs a query vector")
            arguments = {
                "prefetch": [
                    models.Prefetch(
                        query=dense, using=DENSE, filter=scoped, limit=query.candidates
                    ),
                    models.Prefetch(
                        query=sparse, using=SPARSE, filter=scoped, limit=query.candidates
                    ),
                ],
                "query": models.FusionQuery(fusion=models.Fusion.RRF),
            }
        response = self._call(
            self._client.query_points,
            self._collection,
            query_filter=scoped,
            limit=query.limit,
            with_payload=["chunk_id"],
            with_vectors=False,
            **arguments,
        )
        return [
            IndexHit(UUID(point.payload["chunk_id"]), float(point.score))
            for point in response.points
            if point.payload
        ]

    def _call(self, operation: Any, *arguments: Any, **keywords: Any) -> Any:
        try:
            return operation(*arguments, **keywords)
        except ApiException as error:
            if isinstance(error, UnexpectedResponse) and error.status_code == 404:
                # The server lost the collection (a new, empty volume). The next call creates it
                # again; `reindex` then fills it.
                self._ready = False
            raise UnavailableError(UNREACHABLE) from error
