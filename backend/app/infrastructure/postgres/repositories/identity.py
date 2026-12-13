from collections.abc import Collection
from uuid import UUID

from sqlalchemy import Connection, delete, exists, insert, select
from sqlalchemy.dialects.postgresql import insert as upsert

from app.domain.identity.models import Project, ProjectPaper, Workspace
from app.domain.library.models import Paper
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.identity import (
    organizations,
    project_papers,
    projects,
    workspaces,
)
from app.infrastructure.postgres.tables.publications import papers


class PostgresIdentityRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    def organization_exists(self, organization_id: UUID) -> bool:
        statement = select(exists().where(organizations.c.id == organization_id))
        return bool(self._connection.execute(statement).scalar())

    def organization_names(self, organization_ids: Collection[UUID]) -> dict[UUID, str]:
        if not organization_ids:
            return {}
        rows = self._connection.execute(
            select(organizations.c.id, organizations.c.name).where(
                organizations.c.id.in_(list(organization_ids))
            )
        )
        return {row.id: row.name for row in rows}

    def add_workspace(self, workspace: Workspace) -> None:
        self._connection.execute(insert(workspaces).values(to_values(workspace, workspaces)))

    def get_workspace(self, workspace_id: UUID) -> Workspace | None:
        row = self._connection.execute(
            select(workspaces).where(workspaces.c.id == workspace_id)
        ).one_or_none()
        return to_model(Workspace, row) if row else None

    def list_workspaces(self, organization_ids: Collection[UUID]) -> list[Workspace]:
        if not organization_ids:
            return []
        rows = self._connection.execute(
            select(workspaces)
            .where(workspaces.c.organization_id.in_(organization_ids))
            .order_by(workspaces.c.name, workspaces.c.id)
        )
        return [to_model(Workspace, row) for row in rows]

    def add_project(self, project: Project) -> None:
        self._connection.execute(insert(projects).values(to_values(project, projects)))

    def get_project(self, workspace_id: UUID, project_id: UUID) -> Project | None:
        row = self._connection.execute(
            select(projects).where(
                projects.c.workspace_id == workspace_id, projects.c.id == project_id
            )
        ).one_or_none()
        return to_model(Project, row) if row else None

    def list_projects(self, workspace_id: UUID) -> list[Project]:
        rows = self._connection.execute(
            select(projects)
            .where(projects.c.workspace_id == workspace_id)
            .order_by(projects.c.name, projects.c.id)
        )
        return [to_model(Project, row) for row in rows]

    def add_project_paper(self, selection: ProjectPaper) -> bool:
        result = self._connection.execute(
            upsert(project_papers)
            .values(to_values(selection, project_papers))
            .on_conflict_do_nothing(constraint="uq_project_papers_project_id_paper_id")
        )
        return result.rowcount == 1

    def remove_project_paper(self, project_id: UUID, paper_id: UUID) -> bool:
        result = self._connection.execute(
            delete(project_papers).where(
                project_papers.c.project_id == project_id, project_papers.c.paper_id == paper_id
            )
        )
        return result.rowcount == 1

    def list_project_papers(self, project_id: UUID) -> list[Paper]:
        rows = self._connection.execute(
            select(papers)
            .join(project_papers, project_papers.c.paper_id == papers.c.id)
            .where(project_papers.c.project_id == project_id)
            .order_by(papers.c.title, papers.c.id)
        )
        return [to_model(Paper, row) for row in rows]
