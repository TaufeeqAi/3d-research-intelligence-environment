"""Building the chunk index from canonical records (ADR-007, ADR-018).

The index is a projection: it is written only here, from a parse run that is already stored,
and it can be thrown away and rebuilt. Indexing a paper version is idempotent. Chunk
identifiers are a function of the parse run and the chunker version, and index points of the
chunk and the embedding model, so running it again writes nothing new.

The order of the writes makes a crash harmless: chunks are committed to PostgreSQL first, then
their points are written to the index. If the second step fails the event is delivered again,
finds the chunks, and writes the missing points.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.library.documents import load_parse_output
from app.application.ports import (
    BlobStore,
    ChunkIndex,
    Embedder,
    OutboxMessage,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.common.errors import InvariantViolationError
from app.domain.common.ids import new_id
from app.domain.common.text import content_hash, normalize_text
from app.domain.documents.parsed import ParsedDocument
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.models import ParseRun
from app.domain.retrieval.chunking import ChunkDraft, ChunkingSettings, chunk_document
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import (
    DocumentChunk,
    EmbedderIdentity,
    IndexPoint,
    IndexScope,
    chunk_id,
)
from app.domain.retrieval.records import CHUNK_INDEX_PROJECTION, ProjectionVersion
from app.domain.vocabulary import ProjectionStatus

type StoreFactory = Callable[[UUID], BlobStore]

INGESTED_EVENT = "paper_version.ingested"


@dataclass(frozen=True, slots=True)
class IndexReport:
    paper_version_id: UUID
    parse_run_id: UUID
    chunks: int
    points_written: int
    points_removed: int
    collection: str
    projection_version: int

    def as_json(self) -> dict[str, Any]:
        return {
            "paper_version_id": str(self.paper_version_id),
            "parse_run_id": str(self.parse_run_id),
            "chunks": self.chunks,
            "points_written": self.points_written,
            "points_removed": self.points_removed,
            "collection": self.collection,
            "projection_version": self.projection_version,
        }


@dataclass(frozen=True, slots=True)
class IndexStatus:
    collection: str
    projection: ProjectionVersion | None
    chunks: int
    points: int
    missing_points: int
    orphan_points: int

    @property
    def in_sync(self) -> bool:
        return self.missing_points == 0 and self.orphan_points == 0


class IndexingService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        embedder: Embedder,
        index: ChunkIndex,
        *,
        chunking: ChunkingSettings | None = None,
        sparse: Bm25Encoder | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._stores = stores
        self._embedder = embedder
        self._index = index
        self._chunking = chunking or ChunkingSettings()
        self._sparse = sparse or Bm25Encoder()
        self._clock = clock

    @property
    def chunker_version(self) -> str:
        return self._chunking.version

    @property
    def embedder(self) -> EmbedderIdentity:
        return self._embedder.identity

    def versions(self) -> dict[str, Any]:
        """What decides the content of the index; recorded on every run that uses it."""
        return {
            "embedding": self._embedder.identity.as_json(),
            "sparse_encoder": self._sparse.version,
            "chunker": self._chunking.version,
            "collection": self._index.collection,
        }

    # ------------------------------------------------------------------------ events
    def handle_ingested(self, event: OutboxMessage) -> None:
        """Outbox handler for ``paper_version.ingested``."""
        if event.workspace_id is None:
            return
        data = event.payload.get("data") or {}
        parse_run_id = data.get("parse_run_id")
        self.index_version(
            event.tenant_id,
            event.workspace_id,
            event.aggregate_id,
            UUID(parse_run_id) if parse_run_id else None,
        )

    # ---------------------------------------------------------------------- indexing
    def index_version(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        paper_version_id: UUID,
        parse_run_id: UUID | None = None,
        *,
        force: bool = False,
    ) -> IndexReport | None:
        """Index one paper version from its parse run. None when it has no usable parse."""
        with self._uow.begin(tenant_id) as uow:
            parse_run = self._choose_parse_run(uow, workspace_id, paper_version_id, parse_run_id)
            paper_id = uow.retrieval.paper_of_version(paper_version_id)
        if parse_run is None or paper_id is None:
            return None
        return self._index_parse_run(parse_run, paper_id, force=force)

    @staticmethod
    def _choose_parse_run(
        uow: UnitOfWork, workspace_id: UUID, paper_version_id: UUID, parse_run_id: UUID | None
    ) -> ParseRun | None:
        if parse_run_id is not None:
            chosen = uow.library.get_parse_run(workspace_id, parse_run_id)
            if chosen is not None and chosen.paper_version_id != paper_version_id:
                raise InvariantViolationError("the parse run belongs to another paper version")
            return chosen if chosen is not None and chosen.output_storage_key else None
        latest = [
            run
            for run in uow.retrieval.latest_parse_runs(workspace_id)
            if run.paper_version_id == paper_version_id
        ]
        return latest[0] if latest else None

    def _index_parse_run(self, parse_run: ParseRun, paper_id: UUID, *, force: bool) -> IndexReport:
        scope = IndexScope(parse_run.tenant_id, parse_run.workspace_id)
        self._index.ensure()
        with self._uow.begin(parse_run.tenant_id) as uow:
            projection = self._projection(uow, scope)
            chunks = uow.retrieval.list_chunks(parse_run.id, self._chunking.version)
            if not chunks:
                chunks = self._build_chunks(uow, parse_run)
                uow.retrieval.add_chunks(chunks)
            # Chunks of an earlier parse or chunker of this version are superseded.
            current = {chunk.id for chunk in chunks}
            stale = uow.retrieval.chunk_ids_of_version(parse_run.paper_version_id) - current
            uow.retrieval.delete_chunks(stale)

        indexed = self._index.chunk_ids(scope, parse_run.paper_version_id)
        wanted = chunks if force else [chunk for chunk in chunks if chunk.id not in indexed]
        if wanted:
            vectors = self._embedder.embed_documents([_embedding_text(c) for c in wanted])
            self._index.upsert(
                scope,
                [
                    IndexPoint(
                        chunk_id=chunk.id,
                        paper_id=paper_id,
                        paper_version_id=chunk.paper_version_id,
                        parse_run_id=chunk.parse_run_id,
                        chunk_type=chunk.chunk_type,
                        section_kind=chunk.section_kind,
                        page_start=chunk.page_start,
                        page_end=chunk.page_end,
                        content_hash=chunk.content_hash,
                        chunker_version=chunk.chunker_version,
                        projection_version=projection.version,
                        dense=vector,
                        sparse=self._sparse.document(_embedding_text(chunk)),
                    )
                    for chunk, vector in zip(wanted, vectors, strict=True)
                ],
            )
            # The workspace may have been deleted while the vectors were computed (ADR-031).
            # Its rows go before the index is swept for the last time, so either that sweep
            # finds these points, or the rows are gone by now and they are removed here.
            with self._uow.begin(parse_run.tenant_id) as uow:
                deleted = uow.library.get_parse_run(parse_run.workspace_id, parse_run.id) is None
            if deleted:
                self._index.delete(scope, [chunk.id for chunk in wanted])
        extra = indexed - current
        self._index.delete(scope, extra)
        return IndexReport(
            paper_version_id=parse_run.paper_version_id,
            parse_run_id=parse_run.id,
            chunks=len(chunks),
            points_written=len(wanted),
            points_removed=len(extra),
            collection=self._index.collection,
            projection_version=projection.version,
        )

    def _build_chunks(self, uow: UnitOfWork, parse_run: ParseRun) -> list[DocumentChunk]:
        document, problem = load_parse_output(self._stores(parse_run.tenant_id), parse_run)
        if document is None:
            raise InvariantViolationError(f"the parse output cannot be indexed: {problem}")
        sections = {s.ordinal: s.id for s in uow.library.list_sections(parse_run.id)}
        tables = [table.id for table in uow.library.list_tables(parse_run.id)]
        if len(tables) != len(document.tables):
            raise InvariantViolationError("the stored tables do not match the parse output")
        now = self._clock()
        return [
            self._chunk(parse_run, draft, document, sections, tables, now)
            for draft in chunk_document(document, self._chunking)
        ]

    def _chunk(
        self,
        parse_run: ParseRun,
        draft: ChunkDraft,
        document: ParsedDocument,
        sections: dict[int, UUID],
        tables: list[UUID],
        now: datetime,
    ) -> DocumentChunk:
        table_id = None
        if draft.table_ordinal is not None:
            position = [table.ordinal for table in document.tables].index(draft.table_ordinal)
            table_id = tables[position]
        return DocumentChunk(
            id=chunk_id(parse_run.id, self._chunking.version, draft.ordinal),
            tenant_id=parse_run.tenant_id,
            workspace_id=parse_run.workspace_id,
            paper_version_id=parse_run.paper_version_id,
            parse_run_id=parse_run.id,
            section_id=sections.get(draft.section_ordinal)
            if draft.section_ordinal is not None
            else None,
            table_id=table_id,
            chunker_version=self._chunking.version,
            ordinal=draft.ordinal,
            chunk_type=draft.chunk_type,
            section_kind=draft.section_kind,
            heading_text=draft.heading,
            page_start=draft.page_start,
            page_end=draft.page_end,
            char_start=draft.char_start,
            char_end=draft.char_end,
            text=draft.text,
            content_hash=content_hash(normalize_text(draft.text)),
            created_at=now,
            created_by=None,
        )

    def _projection(self, uow: UnitOfWork, scope: IndexScope) -> ProjectionVersion:
        """The workspace's current build of the chunk index for this configuration."""
        latest = uow.retrieval.current_projection(scope.workspace_id, CHUNK_INDEX_PROJECTION)
        details = self.versions()
        if (
            latest is not None
            and latest.status is ProjectionStatus.CURRENT
            and dict(latest.details) == details
        ):
            return latest
        return self._new_projection(uow, scope, latest)

    def _new_projection(
        self, uow: UnitOfWork, scope: IndexScope, latest: ProjectionVersion | None
    ) -> ProjectionVersion:
        now = self._clock()
        projection = ProjectionVersion(
            id=new_id(),
            tenant_id=scope.tenant_id,
            workspace_id=scope.workspace_id,
            projection_name=CHUNK_INDEX_PROJECTION,
            version=latest.version + 1 if latest is not None else 1,
            status=ProjectionStatus.CURRENT,
            built_at=now,
            details=self.versions(),
            created_at=now,
            created_by=None,
        )
        uow.retrieval.add_projection(projection)
        return projection

    # -------------------------------------------------------------------- maintenance
    def reconcile(
        self, tenant_id: UUID, workspace_id: UUID, *, rebuild: bool = False
    ) -> dict[str, Any]:
        """Bring the index in line with the canonical records of one workspace.

        Every paper version is indexed from its newest parse, and points that no chunk stands
        behind are removed. With ``rebuild`` every point is written again under a new
        projection version, as after a change that the identifiers do not reflect.
        """
        scope = IndexScope(tenant_id, workspace_id)
        self._index.ensure()
        with self._uow.begin(tenant_id) as uow:
            parse_runs = uow.retrieval.latest_parse_runs(workspace_id)
            papers = {
                run.paper_version_id: uow.retrieval.paper_of_version(run.paper_version_id)
                for run in parse_runs
            }
            if rebuild:
                latest = uow.retrieval.current_projection(workspace_id, CHUNK_INDEX_PROJECTION)
                self._new_projection(uow, scope, latest)
        reports: list[IndexReport] = []
        for run in parse_runs:
            paper_id = papers[run.paper_version_id]
            if paper_id is not None:
                reports.append(self._index_parse_run(run, paper_id, force=rebuild))

        with self._uow.begin(tenant_id) as uow:
            known = {
                chunk.id
                for _, _, parse_run_id in uow.retrieval.indexed_parse_runs(
                    workspace_id, None, self._chunking.version
                )
                for chunk in uow.retrieval.list_chunks(parse_run_id, self._chunking.version)
            }
        orphans = self._index.chunk_ids(scope) - known
        self._index.delete(scope, orphans)
        return {
            "collection": self._index.collection,
            "paper_versions": len(reports),
            "chunks": sum(report.chunks for report in reports),
            "points_written": sum(report.points_written for report in reports),
            "points_removed": sum(report.points_removed for report in reports) + len(orphans),
            "rebuilt": rebuild,
        }

    def status_for(self, principal: Principal, workspace_id: UUID) -> IndexStatus:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
        return self.status(principal.tenant_id, workspace_id)

    def status(self, tenant_id: UUID, workspace_id: UUID) -> IndexStatus:
        scope = IndexScope(tenant_id, workspace_id)
        with self._uow.begin(tenant_id) as uow:
            projection = uow.retrieval.current_projection(workspace_id, CHUNK_INDEX_PROJECTION)
            known = {
                chunk.id
                for _, _, parse_run_id in uow.retrieval.indexed_parse_runs(
                    workspace_id, None, self._chunking.version
                )
                for chunk in uow.retrieval.list_chunks(parse_run_id, self._chunking.version)
            }
        points = self._index.chunk_ids(scope)
        return IndexStatus(
            collection=self._index.collection,
            projection=projection,
            chunks=len(known),
            points=len(points),
            missing_points=len(known - points),
            orphan_points=len(points - known),
        )


def _embedding_text(chunk: DocumentChunk) -> str:
    """What is embedded and indexed for a chunk: its section heading, then its text.

    The heading gives a short chunk its context ("Limitations", "Table 2"). The stored chunk
    text is unchanged, so quotations are still exact.
    """
    return f"{chunk.heading_text}\n{chunk.text}" if chunk.heading_text else chunk.text
