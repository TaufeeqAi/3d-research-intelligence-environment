"""Who the caller is, and the workspaces and projects they work in."""

from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.ports import AccessTokenVerifier, PrincipalDirectory, UnitOfWorkFactory
from app.domain.common.errors import (
    InvalidInputError,
    NotFoundError,
    SessionEndedError,
    UnauthenticatedError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal, Project, ProjectPaper, Workspace
from app.domain.identity.overview import WorkspaceOverview
from app.domain.identity.policy import Permission, authorize, is_allowed
from app.domain.library.identifiers import PaperIdentifier
from app.domain.library.models import Paper
from app.domain.vocabulary import RecordStatus


def _required(value: str, field: str) -> str:
    text = value.strip()
    if not text:
        raise InvalidInputError(f"{field} must not be empty")
    return text


class IdentityService:
    def __init__(
        self,
        directory: PrincipalDirectory,
        uow: UnitOfWorkFactory,
        clock: Clock = utc_now,
        tokens: AccessTokenVerifier | None = None,
    ) -> None:
        self._directory = directory
        self._uow = uow
        self._clock = clock
        self._tokens = tokens

    def authenticate(self, issuer: str, subject: str) -> Principal:
        """Turn an identity that the caller has already verified into a principal."""
        principal = self._directory.resolve(issuer, subject)
        if principal is None:
            raise UnauthenticatedError("this identity is not registered or is not active")
        return principal

    def authenticate_token(self, token: str) -> Principal:
        """The principal a bearer access token proves (ADR-029). Only the token's issuer and
        subject identify the caller; the user must have been registered under them."""
        if self._tokens is None:
            raise UnauthenticatedError("this server does not accept access tokens")
        verified = self._tokens.verify(token)
        principal = self.authenticate(verified.issuer, verified.subject)
        ended = principal.sessions_valid_from
        # No tolerance for clock differences: in doubt the person signs in once more (ADR-035).
        if ended is not None and verified.session_started_at < ended:
            raise SessionEndedError("this session was ended; sign in again")
        return principal

    def organization_names(self, principal: Principal) -> dict[UUID, str]:
        """Names of the organizations the caller holds a role in."""
        with self._uow.begin(principal.tenant_id) as uow:
            return uow.identity.organization_names(list(principal.roles))

    # ------------------------------------------------------------------ workspaces
    def list_workspaces(self, principal: Principal) -> list[Workspace]:
        """The workspaces the caller may read. A role that cannot open a workspace, such as
        the system operator's, does not list it either."""
        readable = [org for org in principal.roles if is_allowed(principal, org, Permission.READ)]
        with self._uow.begin(principal.tenant_id) as uow:
            workspaces = uow.identity.list_workspaces(readable)
        if principal.token is None:
            return workspaces
        # The same ones ``open_workspace`` lets a program into.
        return [
            workspace
            for workspace in workspaces
            if principal.may_enter(workspace.id) and workspace.status is RecordStatus.ACTIVE
        ]

    def get_workspace(self, principal: Principal, workspace_id: UUID) -> Workspace:
        with self._uow.begin(principal.tenant_id) as uow:
            return open_workspace(uow, principal, workspace_id, Permission.READ)

    def workspace_overview(self, principal: Principal, workspace_id: UUID) -> WorkspaceOverview:
        """How much the workspace holds and what waits for people, in one read."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return uow.overview.workspace_overview(workspace_id)

    def create_workspace(self, principal: Principal, organization_id: UUID, name: str) -> Workspace:
        authorize(principal, organization_id, Permission.MANAGE_WORKSPACES)
        workspace = Workspace(
            id=new_id(),
            tenant_id=principal.tenant_id,
            organization_id=organization_id,
            name=_required(name, "name"),
            status=RecordStatus.ACTIVE,
            created_at=self._clock(),
            created_by=principal.user_id,
        )
        with self._uow.begin(principal.tenant_id) as uow:
            if not uow.identity.organization_exists(organization_id):
                raise NotFoundError("organization", organization_id)
            uow.identity.add_workspace(workspace)
            uow.activity.record(
                actor=principal,
                action="workspace.created",
                object_type="workspace",
                object_id=workspace.id,
                workspace_id=workspace.id,
                after={"name": workspace.name, "organization_id": str(organization_id)},
            )
        return workspace

    # -------------------------------------------------------------------- projects
    def list_projects(self, principal: Principal, workspace_id: UUID) -> list[Project]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return uow.identity.list_projects(workspace_id)

    def create_project(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        name: str,
        description: str | None = None,
        research_focus: str | None = None,
    ) -> Project:
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.MANAGE_PROJECTS)
            project = Project(
                id=new_id(),
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                name=_required(name, "name"),
                description=description,
                research_focus=research_focus,
                status=RecordStatus.ACTIVE,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.identity.add_project(project)
            uow.activity.record(
                actor=principal,
                action="project.created",
                object_type="project",
                object_id=project.id,
                workspace_id=workspace.id,
                project_id=project.id,
                after={"name": project.name},
            )
        return project

    def add_paper_to_project(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, paper_id: UUID
    ) -> None:
        """Select a library paper into a project. Selecting it twice changes nothing."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.MANAGE_PROJECTS)
            if uow.identity.get_project(workspace_id, project_id) is None:
                raise NotFoundError("project", project_id)
            if uow.library.get_paper(workspace_id, paper_id) is None:
                raise NotFoundError("paper", paper_id)
            selection = ProjectPaper(
                id=new_id(),
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                project_id=project_id,
                paper_id=paper_id,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            if uow.identity.add_project_paper(selection):
                uow.activity.record(
                    actor=principal,
                    action="project.paper_added",
                    object_type="project",
                    object_id=project_id,
                    workspace_id=workspace.id,
                    project_id=project_id,
                    after={"paper_id": str(paper_id)},
                )

    def remove_paper_from_project(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, paper_id: UUID
    ) -> None:
        """Take a paper out of a project. The paper stays in the library, with everything
        extracted from it; it is no longer searched or answered from in this project."""
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.MANAGE_PROJECTS)
            if uow.identity.get_project(workspace_id, project_id) is None:
                raise NotFoundError("project", project_id)
            if not uow.identity.remove_project_paper(project_id, paper_id):
                raise NotFoundError("paper in project", paper_id)
            uow.activity.record(
                actor=principal,
                action="project.paper_removed",
                object_type="project",
                object_id=project_id,
                workspace_id=workspace.id,
                project_id=project_id,
                before={"paper_id": str(paper_id)},
            )

    def list_project_papers(
        self, principal: Principal, workspace_id: UUID, project_id: UUID
    ) -> list[tuple[Paper, list[PaperIdentifier]]]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if uow.identity.get_project(workspace_id, project_id) is None:
                raise NotFoundError("project", project_id)
            papers = uow.identity.list_project_papers(project_id)
            identifiers = uow.library.identifiers_of([paper.id for paper in papers])
            return [(paper, identifiers.get(paper.id, [])) for paper in papers]
