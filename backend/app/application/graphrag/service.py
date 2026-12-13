"""Reading the community index and asking for builds (the API's use cases)."""

from dataclasses import dataclass
from uuid import UUID

from app.application.access import check_page, open_workspace
from app.application.graphrag.indexer import GraphRagIndexer
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.graphrag.models import Community, CommunityMember, GraphRagIndex
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission

MAX_BUILDS = 20
MAX_QUERY = 200


@dataclass(frozen=True, slots=True)
class IndexStatus:
    current: GraphRagIndex | None
    # The newest builds of any state, newest first.
    builds: list[GraphRagIndex]
    # Whether the graph changed after the current build was made.
    stale: bool
    # Communities per level of the current build.
    levels: dict[int, int]

    @property
    def active(self) -> GraphRagIndex | None:
        return next((build for build in self.builds if build.status.is_active), None)


@dataclass(frozen=True, slots=True)
class CommunityPage:
    index: GraphRagIndex | None
    items: list[Community]


@dataclass(frozen=True, slots=True)
class CommunityDetail:
    index: GraphRagIndex
    community: Community
    members: list[CommunityMember]
    parent: Community | None
    children: list[Community]


class GraphRagService:
    def __init__(self, uow: UnitOfWorkFactory, indexer: GraphRagIndexer) -> None:
        self._uow = uow
        self._indexer = indexer

    def status(self, principal: Principal, workspace_id: UUID) -> IndexStatus:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            current = uow.graphrag.current_index(workspace_id)
            projection = uow.graph.projection(workspace_id)
            stale = current is not None and (
                current.stale_since is not None
                or (projection is not None and current.projection_version_id != projection.id)
            )
            return IndexStatus(
                current=current,
                builds=uow.graphrag.list_indexes(workspace_id, MAX_BUILDS),
                stale=stale,
                levels=uow.graphrag.levels(current.id) if current else {},
            )

    def request_build(self, principal: Principal, workspace_id: UUID) -> tuple[GraphRagIndex, bool]:
        """Ask the worker to build the index; returns the build and whether it is new."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.MANAGE_WORKSPACES)
        return self._indexer.request(principal.tenant_id, workspace_id, actor=principal)

    def communities(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        level: int | None = None,
        parent_id: UUID | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> CommunityPage:
        check_page(limit, offset)
        text = (query or "").strip() or None
        if text is not None and len(text) > MAX_QUERY:
            raise InvalidInputError(f"q must be at most {MAX_QUERY} characters")
        if level is not None and level < 0:
            raise InvalidInputError("level must not be negative")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            index = uow.graphrag.current_index(workspace_id)
            if index is None:
                return CommunityPage(None, [])
            return CommunityPage(
                index,
                uow.graphrag.list_communities(
                    index.id,
                    level=level,
                    parent_id=parent_id,
                    text=text,
                    limit=limit,
                    offset=offset,
                ),
            )

    def community(
        self, principal: Principal, workspace_id: UUID, community_id: UUID
    ) -> CommunityDetail:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            community = uow.graphrag.get_community(workspace_id, community_id)
            if community is None:
                raise NotFoundError("community", community_id)
            index = self._index(uow, workspace_id, community.index_id)
            parent = (
                uow.graphrag.get_community(workspace_id, community.parent_id)
                if community.parent_id
                else None
            )
            children = uow.graphrag.list_communities(
                index.id, level=community.level + 1, parent_id=community.id, text=None,
                limit=200, offset=0,
            )  # fmt: skip
            members = uow.graphrag.members_of([community.id]).get(community.id, [])
            return CommunityDetail(index, community, members, parent, children)

    @staticmethod
    def _index(uow: UnitOfWork, workspace_id: UUID, index_id: UUID) -> GraphRagIndex:
        index = uow.graphrag.get_index(workspace_id, index_id)
        if index is None:  # pragma: no cover - a foreign key holds the build
            raise NotFoundError("community index build", index_id)
        return index
