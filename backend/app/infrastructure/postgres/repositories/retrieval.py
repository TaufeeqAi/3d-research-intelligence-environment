from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Table, and_, delete, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from app.domain.common.ids import new_id
from app.domain.library.models import EvidenceSpan, ParseRun
from app.domain.research.models import CitationRecord
from app.domain.retrieval.models import DocumentChunk
from app.domain.retrieval.records import EvaluationRun, ProjectionVersion, RunRecord
from app.domain.vocabulary import (
    ParseStatus,
    ProjectionStatus,
    ResearchWorkflow,
    SpanKind,
    VerificationStatus,
)
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.evidence import source_spans
from app.infrastructure.postgres.tables.governance import (
    evaluation_runs,
    research_run_citations,
    research_runs,
    retrieval_runs,
)
from app.infrastructure.postgres.tables.projections import document_chunks, projection_versions
from app.infrastructure.postgres.tables.publications import paper_versions, parse_runs

_RUN_TABLES: dict[str, Table] = {"retrieval": retrieval_runs, "research": research_runs}
_BATCH = 500


class PostgresRetrievalRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ---------------------------------------------------------------------- chunks
    def add_chunks(self, chunks: Sequence[DocumentChunk]) -> None:
        for start in range(0, len(chunks), _BATCH):
            self._connection.execute(
                upsert(document_chunks)
                .values([to_values(c, document_chunks) for c in chunks[start : start + _BATCH]])
                .on_conflict_do_nothing(index_elements=["id"])
            )

    def list_chunks(self, parse_run_id: UUID, chunker_version: str) -> list[DocumentChunk]:
        rows = self._connection.execute(
            select(document_chunks)
            .where(
                document_chunks.c.parse_run_id == parse_run_id,
                document_chunks.c.chunker_version == chunker_version,
            )
            .order_by(document_chunks.c.ordinal)
        )
        return [to_model(DocumentChunk, row) for row in rows]

    def get_chunks(
        self, workspace_id: UUID, chunk_ids: Collection[UUID]
    ) -> dict[UUID, DocumentChunk]:
        if not chunk_ids:
            return {}
        rows = self._connection.execute(
            select(document_chunks).where(
                document_chunks.c.workspace_id == workspace_id,
                document_chunks.c.id.in_(chunk_ids),
            )
        )
        return {row.id: to_model(DocumentChunk, row) for row in rows}

    def chunk_ids_of_version(self, paper_version_id: UUID) -> set[UUID]:
        rows = self._connection.execute(
            select(document_chunks.c.id).where(
                document_chunks.c.paper_version_id == paper_version_id
            )
        )
        return {row.id for row in rows}

    def delete_chunks(self, chunk_ids: Collection[UUID]) -> None:
        if chunk_ids:
            self._connection.execute(
                delete(document_chunks).where(document_chunks.c.id.in_(chunk_ids))
            )

    def indexed_parse_runs(
        self, workspace_id: UUID, paper_ids: Collection[UUID] | None, chunker_version: str
    ) -> list[tuple[UUID, UUID, UUID]]:
        """(paper, paper version, parse run) of everything that has chunks, in a stable order."""
        statement = (
            select(
                paper_versions.c.paper_id,
                document_chunks.c.paper_version_id,
                document_chunks.c.parse_run_id,
            )
            .join(paper_versions, paper_versions.c.id == document_chunks.c.paper_version_id)
            .where(
                document_chunks.c.workspace_id == workspace_id,
                document_chunks.c.chunker_version == chunker_version,
            )
            .distinct()
        )
        if paper_ids is not None:
            statement = statement.where(paper_versions.c.paper_id.in_(paper_ids))
        rows = self._connection.execute(statement).all()
        return sorted((row.paper_id, row.paper_version_id, row.parse_run_id) for row in rows)

    def latest_parse_runs(self, workspace_id: UUID) -> list[ParseRun]:
        """The newest successful parse with stored output of every paper version."""
        rows = self._connection.execute(
            select(parse_runs)
            .where(
                parse_runs.c.workspace_id == workspace_id,
                parse_runs.c.status == ParseStatus.SUCCEEDED.value,
                parse_runs.c.output_storage_key.is_not(None),
            )
            .order_by(parse_runs.c.id)
        )
        newest: dict[UUID, ParseRun] = {}
        for row in rows:
            newest[row.paper_version_id] = to_model(ParseRun, row)
        return list(newest.values())

    def paper_of_version(self, paper_version_id: UUID) -> UUID | None:
        return self._connection.execute(
            select(paper_versions.c.paper_id).where(paper_versions.c.id == paper_version_id)
        ).scalar_one_or_none()

    def version_labels(self, version_ids: Collection[UUID]) -> dict[UUID, tuple[UUID, str]]:
        """Paper and label of each version."""
        if not version_ids:
            return {}
        rows = self._connection.execute(
            select(
                paper_versions.c.id, paper_versions.c.paper_id, paper_versions.c.version_label
            ).where(paper_versions.c.id.in_(version_ids))
        )
        return {row.id: (row.paper_id, row.version_label) for row in rows}

    # ----------------------------------------------------------------------- spans
    def find_span(
        self,
        parse_run_id: UUID,
        span_kind: SpanKind,
        char_start: int | None,
        char_end: int | None,
        table_id: UUID | None,
        content_hash: str,
    ) -> EvidenceSpan | None:
        """An existing span at exactly this location, so citing it again adds no row."""
        statement = select(source_spans).where(
            source_spans.c.parse_run_id == parse_run_id,
            source_spans.c.span_kind == span_kind.value,
            source_spans.c.content_hash == content_hash,
        )
        if char_start is not None:
            statement = statement.where(
                source_spans.c.char_start == char_start, source_spans.c.char_end == char_end
            )
        if table_id is not None:
            statement = statement.where(source_spans.c.table_id == table_id)
        row = self._connection.execute(statement.order_by(source_spans.c.id).limit(1)).first()
        return to_model(EvidenceSpan, row) if row else None

    def chunks_for_spans(
        self, span_ids: Collection[UUID], chunker_version: str
    ) -> dict[UUID, UUID]:
        if not span_ids:
            return {}
        chunk = document_chunks
        overlap = and_(
            chunk.c.char_start.is_not(None),
            source_spans.c.char_start.is_not(None),
            chunk.c.char_start < source_spans.c.char_end,
            source_spans.c.char_start < chunk.c.char_end,
        )
        rows = self._connection.execute(
            select(source_spans.c.id.label("span_id"), chunk.c.id.label("chunk_id"))
            .join(
                chunk,
                and_(
                    chunk.c.parse_run_id == source_spans.c.parse_run_id,
                    chunk.c.chunker_version == chunker_version,
                    or_(
                        overlap,
                        and_(
                            source_spans.c.table_id.is_not(None),
                            chunk.c.table_id == source_spans.c.table_id,
                        ),
                    ),
                ),
            )
            .where(source_spans.c.id.in_(list(span_ids)))
            .order_by(source_spans.c.id, chunk.c.ordinal)
        )
        found: dict[UUID, UUID] = {}
        for row in rows:
            found.setdefault(row.span_id, row.chunk_id)  # the first chunk holding it
        return found

    # ----------------------------------------------------------------- projections
    def current_projection(self, workspace_id: UUID, name: str) -> ProjectionVersion | None:
        row = self._connection.execute(
            select(projection_versions)
            .where(
                projection_versions.c.workspace_id == workspace_id,
                projection_versions.c.projection_name == name,
            )
            .order_by(projection_versions.c.version.desc())
            .limit(1)
        ).first()
        return to_model(ProjectionVersion, row) if row else None

    def add_projection(self, projection: ProjectionVersion) -> None:
        self._connection.execute(
            update(projection_versions)
            .where(
                projection_versions.c.workspace_id == projection.workspace_id,
                projection_versions.c.projection_name == projection.projection_name,
                projection_versions.c.status == ProjectionStatus.CURRENT.value,
            )
            .values(status=ProjectionStatus.STALE.value)
        )
        self._connection.execute(
            insert(projection_versions).values(to_values(projection, projection_versions))
        )

    # ------------------------------------------------------------------------ runs
    def add_run(self, kind: str, run: RunRecord) -> None:
        table = _RUN_TABLES[kind]
        self._connection.execute(insert(table).values(to_values(run, table)))

    def finish_run(self, kind: str, run: RunRecord) -> None:
        table = _RUN_TABLES[kind]
        self._connection.execute(
            update(table)
            .where(table.c.id == run.id, table.c.status == "running")
            .values(
                status=run.status.value,
                outputs=_json(run.outputs),
                error=_json(run.error),
                versions=dict(run.versions),
                finished_at=run.finished_at,
            )
        )

    def get_run(
        self,
        kind: str,
        project_id: UUID,
        run_id: UUID,
        *,
        workflow: ResearchWorkflow | None = None,
    ) -> RunRecord | None:
        table = _RUN_TABLES[kind]
        query = select(table).where(table.c.project_id == project_id, table.c.id == run_id)
        if workflow is not None:
            query = query.where(table.c.workflow == workflow.value)
        row = self._connection.execute(query).one_or_none()
        return to_model(RunRecord, row) if row else None

    def list_runs(
        self,
        kind: str,
        project_id: UUID,
        limit: int,
        offset: int,
        *,
        workflow: ResearchWorkflow | None = None,
    ) -> list[RunRecord]:
        table = _RUN_TABLES[kind]
        query = select(table).where(table.c.project_id == project_id)
        if workflow is not None:
            query = query.where(table.c.workflow == workflow.value)
        rows = self._connection.execute(
            query.order_by(table.c.id.desc()).limit(limit).offset(offset)
        )
        return [to_model(RunRecord, row) for row in rows]

    def add_citations(self, run: RunRecord, citations: Sequence[CitationRecord]) -> None:
        if not citations:
            return
        self._connection.execute(
            insert(research_run_citations).values(
                [
                    {
                        "id": new_id(),
                        "tenant_id": run.tenant_id,
                        "workspace_id": run.workspace_id,
                        "project_id": run.project_id,
                        "research_run_id": run.id,
                        "evidence_span_id": citation.span_id,
                        "statement_ordinal": citation.statement_ordinal,
                        "ordinal": citation.ordinal,
                        "verification_status": citation.verification_status.value,
                        "verification_details": dict(citation.details),
                        "created_by": run.created_by,
                    }
                    for citation in citations
                ]
            )
        )

    def list_citations(self, run_id: UUID) -> list[CitationRecord]:
        rows = self._connection.execute(
            select(research_run_citations)
            .where(research_run_citations.c.research_run_id == run_id)
            .order_by(research_run_citations.c.statement_ordinal, research_run_citations.c.ordinal)
        )
        return [
            CitationRecord(
                span_id=row.evidence_span_id,
                statement_ordinal=row.statement_ordinal,
                ordinal=row.ordinal,
                verification_status=VerificationStatus(row.verification_status),
                details=row.verification_details,
            )
            for row in rows
        ]

    def add_evaluation_run(self, run: EvaluationRun) -> None:
        self._connection.execute(insert(evaluation_runs).values(to_values(run, evaluation_runs)))

    def get_evaluation_run(self, run_id: UUID) -> EvaluationRun | None:
        row = self._connection.execute(
            select(evaluation_runs).where(evaluation_runs.c.id == run_id)
        ).one_or_none()
        return to_model(EvaluationRun, row) if row else None


def _json(value: Any) -> Any:
    return dict(value) if value is not None else None
