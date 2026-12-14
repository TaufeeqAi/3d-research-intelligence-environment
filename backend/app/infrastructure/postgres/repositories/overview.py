from collections.abc import Callable
from enum import StrEnum
from uuid import UUID

from sqlalchemy import Column, Connection, Select, Table, func, select
from sqlalchemy.dialects.postgresql import distinct_on

from app.domain.identity.overview import WorkspaceOverview
from app.domain.vocabulary import (
    ConflictStatus,
    EntityStatus,
    HypothesisStatus,
    IngestionState,
    RecordStatus,
    ReviewStatus,
)
from app.infrastructure.postgres.tables.analysis import conflict_assessments, hypotheses
from app.infrastructure.postgres.tables.entities import entities, relationships
from app.infrastructure.postgres.tables.experiments import results
from app.infrastructure.postgres.tables.extraction import claims
from app.infrastructure.postgres.tables.governance import ingestion_jobs
from app.infrastructure.postgres.tables.identity import projects
from app.infrastructure.postgres.tables.publications import paper_versions, papers


class PostgresOverviewRepository:
    """Counts for a workspace's overview, each one aggregate query under row-level security."""

    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def _count(self, table: Table, workspace_id: UUID, *conditions: object) -> int:
        statement = (
            select(func.count())
            .select_from(table)
            .where(table.c.workspace_id == workspace_id, *conditions)  # type: ignore[arg-type]
        )
        return int(self._connection.execute(statement).scalar_one())

    def _grouped[E: StrEnum](
        self, statement: Select[str, int], parse: Callable[[str], E]
    ) -> dict[E, int]:
        return {parse(key): int(count) for key, count in self._connection.execute(statement)}

    def _by_status[E: StrEnum](
        self,
        table: Table,
        column: Column[str],
        workspace_id: UUID,
        parse: Callable[[str], E],
        *conditions: object,
    ) -> dict[E, int]:
        statement = (
            select(column, func.count())
            .where(table.c.workspace_id == workspace_id, *conditions)  # type: ignore[arg-type]
            .group_by(column)
        )
        return self._grouped(statement, parse)

    def workspace_overview(self, workspace_id: UUID) -> WorkspaceOverview:
        latest_jobs = (
            select(ingestion_jobs.c.state)
            .where(ingestion_jobs.c.workspace_id == workspace_id)
            .ext(distinct_on(ingestion_jobs.c.paper_version_id))
            # UUIDv7 identifiers sort by creation time, so the first row is the latest job.
            .order_by(ingestion_jobs.c.paper_version_id, ingestion_jobs.c.id.desc())
            .subquery()
        )
        ingestion = self._grouped(
            select(latest_jobs.c.state, func.count()).group_by(latest_jobs.c.state),
            IngestionState,
        )
        return WorkspaceOverview(
            papers=self._count(papers, workspace_id),
            paper_versions=self._count(paper_versions, workspace_id),
            projects=self._count(projects, workspace_id, projects.c.status == RecordStatus.ACTIVE),
            entities=self._count(entities, workspace_id, entities.c.status == EntityStatus.ACTIVE),
            ingestion=ingestion,
            claims=self._by_status(
                claims,
                claims.c.review_status,
                workspace_id,
                ReviewStatus,
                claims.c.superseded_by_id.is_(None),
            ),
            results=self._by_status(
                results,
                results.c.review_status,
                workspace_id,
                ReviewStatus,
                results.c.superseded_by_id.is_(None),
            ),
            relationships=self._by_status(
                relationships,
                relationships.c.review_status,
                workspace_id,
                ReviewStatus,
                relationships.c.superseded_by_id.is_(None),
            ),
            conflicts=self._by_status(
                conflict_assessments,
                conflict_assessments.c.status,
                workspace_id,
                ConflictStatus,
                conflict_assessments.c.is_current.is_(True),
            ),
            hypotheses=self._by_status(
                hypotheses, hypotheses.c.status, workspace_id, HypothesisStatus
            ),
        )
