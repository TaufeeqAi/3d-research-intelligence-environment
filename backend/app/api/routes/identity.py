from uuid import UUID

from fastapi import APIRouter, status

from app.api import schemas
from app.api.dependencies import IdentityDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.routes.library import paper_out
from app.domain.identity.policy import permissions_in

router = APIRouter(route_class=GuardedRoute, tags=["identity"], responses=ERROR_RESPONSES)


@router.get("/me", operation_id="getMe")
def get_me(principal: PrincipalDep, identity: IdentityDep) -> schemas.Me:
    names = identity.organization_names(principal)
    return schemas.Me(
        user_id=principal.user_id,
        tenant_id=principal.tenant_id,
        display_name=principal.display_name,
        roles=[
            schemas.RoleAssignment(
                organization_id=organization_id,
                organization_name=names.get(organization_id, ""),
                role=role,
                permissions=sorted(permissions_in(principal, organization_id)),
            )
            for organization_id, role in principal.roles.items()
        ],
    )


@router.get("/workspaces", operation_id="listWorkspaces")
def list_workspaces(principal: PrincipalDep, identity: IdentityDep) -> schemas.WorkspaceList:
    workspaces = identity.list_workspaces(principal)
    return schemas.WorkspaceList(
        items=[schemas.Workspace.model_validate(workspace) for workspace in workspaces]
    )


@router.post("/workspaces", operation_id="createWorkspace", status_code=status.HTTP_201_CREATED)
def create_workspace(
    body: schemas.WorkspaceCreate, principal: PrincipalDep, identity: IdentityDep
) -> schemas.Workspace:
    workspace = identity.create_workspace(principal, body.organization_id, body.name)
    return schemas.Workspace.model_validate(workspace)


@router.get("/workspaces/{workspace_id}", operation_id="getWorkspace")
def get_workspace(
    workspace_id: UUID, principal: PrincipalDep, identity: IdentityDep
) -> schemas.Workspace:
    return schemas.Workspace.model_validate(identity.get_workspace(principal, workspace_id))


@router.get("/workspaces/{workspace_id}/overview", operation_id="getWorkspaceOverview")
def get_workspace_overview(
    workspace_id: UUID, principal: PrincipalDep, identity: IdentityDep
) -> schemas.WorkspaceOverview:
    """Counts of the workspace's papers, ingestion, extracted records and open work."""
    return schemas.WorkspaceOverview.model_validate(
        identity.workspace_overview(principal, workspace_id)
    )


@router.get("/workspaces/{workspace_id}/projects", operation_id="listProjects")
def list_projects(
    workspace_id: UUID, principal: PrincipalDep, identity: IdentityDep
) -> schemas.ProjectList:
    projects = identity.list_projects(principal, workspace_id)
    return schemas.ProjectList(
        items=[schemas.Project.model_validate(project) for project in projects]
    )


@router.post(
    "/workspaces/{workspace_id}/projects",
    operation_id="createProject",
    status_code=status.HTTP_201_CREATED,
)
def create_project(
    workspace_id: UUID, body: schemas.ProjectCreate, principal: PrincipalDep, identity: IdentityDep
) -> schemas.Project:
    project = identity.create_project(
        principal,
        workspace_id,
        name=body.name,
        description=body.description,
        research_focus=body.research_focus,
    )
    return schemas.Project.model_validate(project)


@router.get(
    "/workspaces/{workspace_id}/projects/{project_id}/papers", operation_id="listProjectPapers"
)
def list_project_papers(
    workspace_id: UUID, project_id: UUID, principal: PrincipalDep, identity: IdentityDep
) -> schemas.PaperList:
    papers = identity.list_project_papers(principal, workspace_id, project_id)
    return schemas.PaperList(items=[paper_out(paper, identifiers) for paper, identifiers in papers])


@router.put(
    "/workspaces/{workspace_id}/projects/{project_id}/papers/{paper_id}",
    operation_id="addProjectPaper",
    status_code=status.HTTP_204_NO_CONTENT,
)
def add_project_paper(
    workspace_id: UUID,
    project_id: UUID,
    paper_id: UUID,
    principal: PrincipalDep,
    identity: IdentityDep,
) -> None:
    """Select a library paper into a project. Repeating the call changes nothing."""
    identity.add_paper_to_project(principal, workspace_id, project_id, paper_id)


@router.delete(
    "/workspaces/{workspace_id}/projects/{project_id}/papers/{paper_id}",
    operation_id="removeProjectPaper",
    status_code=status.HTTP_204_NO_CONTENT,
)
def remove_project_paper(
    workspace_id: UUID,
    project_id: UUID,
    paper_id: UUID,
    principal: PrincipalDep,
    identity: IdentityDep,
) -> None:
    """Take a paper out of a project. It stays in the library with everything extracted."""
    identity.remove_paper_from_project(principal, workspace_id, project_id, paper_id)
