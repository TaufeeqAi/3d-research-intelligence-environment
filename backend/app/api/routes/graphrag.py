"""The GraphRAG community index: its builds, communities and reports (ADR-013)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api import schemas
from app.api.dependencies import GraphRagDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.application.graphrag.service import CommunityDetail
from app.domain.graphrag.models import Community, GraphRagIndex

router = APIRouter(
    route_class=GuardedRoute, prefix="/workspaces/{workspace_id}/graphrag", tags=["graphrag"]
)

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]


def _build(index: GraphRagIndex | None) -> schemas.GraphRagBuild | None:
    return schemas.GraphRagBuild.model_validate(index) if index else None


def _community(community: Community) -> schemas.Community:
    return schemas.Community.model_validate(community)


@router.get("", operation_id="getGraphRagStatus", responses=ERROR_RESPONSES)
def get_graphrag_status(
    workspace_id: UUID, principal: PrincipalDep, graphrag: GraphRagDep
) -> schemas.GraphRagStatus:
    """The current build of the community index, the build in progress and recent builds.

    ``stale`` is true when the knowledge graph changed after the current build; the build is
    still used until a new one replaces it.
    """
    found = graphrag.status(principal, workspace_id)
    return schemas.GraphRagStatus(
        current=_build(found.current),
        active=_build(found.active),
        builds=[schemas.GraphRagBuild.model_validate(build) for build in found.builds],
        stale=found.stale,
        levels=[
            schemas.CommunityLevel(level=level, communities=count)
            for level, count in sorted(found.levels.items())
        ],
    )


@router.post(
    "/builds",
    operation_id="requestGraphRagBuild",
    status_code=status.HTTP_202_ACCEPTED,
    responses=ERROR_RESPONSES,
)
def request_graphrag_build(
    workspace_id: UUID, principal: PrincipalDep, graphrag: GraphRagDep, response: Response
) -> schemas.GraphRagBuildRequest:
    """Ask the worker to build the community index from the current knowledge graph.

    Needs the permission to manage the workspace, because a build may call a model and cost
    money. If a build is already waiting or running, that build is returned (status 200)
    instead of starting another. A build whose inputs are unchanged since the current one
    finishes as ``skipped``.
    """
    build, created = graphrag.request_build(principal, workspace_id)
    if not created:
        response.status_code = status.HTTP_200_OK
    return schemas.GraphRagBuildRequest(build=schemas.GraphRagBuild.model_validate(build),
                                        created=created)  # fmt: skip


@router.get("/communities", operation_id="listCommunities", responses=ERROR_RESPONSES)
def list_communities(
    workspace_id: UUID,
    principal: PrincipalDep,
    graphrag: GraphRagDep,
    level: Annotated[int | None, Query(ge=0, le=100)] = None,
    parent_id: UUID | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.CommunityList:
    """Communities of the current build, broadest level first, largest first within a level.

    ``q`` matches titles and summaries. Reports are generated guides to the corpus, not
    evidence; each finding names the evidence spans it rests on.
    """
    page = graphrag.communities(
        principal, workspace_id, level=level, parent_id=parent_id, query=q, limit=limit,
        offset=offset,
    )  # fmt: skip
    return schemas.CommunityList(
        index_id=page.index.id if page.index else None,
        index_version=page.index.version if page.index else None,
        items=[_community(community) for community in page.items],
    )


def _detail(found: CommunityDetail) -> schemas.CommunityDetail:
    return schemas.CommunityDetail(
        **_community(found.community).model_dump(),
        index_version=found.index.version,
        members=[schemas.CommunityMember.model_validate(member) for member in found.members],
        parent=schemas.CommunityRef.model_validate(found.parent) if found.parent else None,
        children=[schemas.CommunityRef.model_validate(child) for child in found.children],
    )


@router.get("/communities/{community_id}", operation_id="getCommunity", responses=ERROR_RESPONSES)
def get_community(
    workspace_id: UUID, community_id: UUID, principal: PrincipalDep, graphrag: GraphRagDep
) -> schemas.CommunityDetail:
    """One community with its report, members, parent and children."""
    return _detail(graphrag.community(principal, workspace_id, community_id))
