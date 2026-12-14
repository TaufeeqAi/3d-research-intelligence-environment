"""Reading the graph to draw it: the scene, the evidence of its edges and the semantic map.

The scene is the current build of the knowledge graph, scoped to the caller's workspace (and
project), folded for drawing and bounded (ADR-028). Every edge it draws names the graph edges
it stands for, and the evidence read here resolves each of those to its canonical record and
the quoted spans that support it.
"""

from collections import defaultdict
from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from app.application.graph.semantic import SemanticPoint, project
from app.application.graph.service import GraphService
from app.application.ports import ChunkIndex, UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import InvalidInputError, NotFoundError, UnavailableError
from app.domain.graph.models import GraphEdge, GraphFilter, GraphNode
from app.domain.graph.scene import Scene, SceneOptions, build_scene, edge_spans
from app.domain.graphrag.models import Community, NodeKey, NodeType
from app.domain.identity.models import Principal
from app.domain.library.models import EvidenceSpan
from app.domain.retrieval.models import EmbedderIdentity, IndexScope
from app.domain.retrieval.records import ProjectionVersion
from app.domain.vocabulary import RefType

MAX_EVIDENCE_EDGES = 100
MAX_QUOTES = 10
MAX_SEMANTIC_PAPERS = 5000
_MEMBER_TYPES = {RefType.PAPER: NodeType.PAPER, RefType.ENTITY: NodeType.ENTITY}


@dataclass(frozen=True, slots=True)
class SceneCommunity:
    community: Community
    # Members among the nodes of the scene.
    size: int


@dataclass(frozen=True, slots=True)
class SceneView:
    projection: ProjectionVersion
    options: SceneOptions
    scene: Scene
    # Graph node id -> the communities of the current GraphRAG build that hold it.
    memberships: dict[UUID, list[UUID]]
    communities: list[SceneCommunity]
    community_index_version: int | None
    community_index_stale: bool


@dataclass(frozen=True, slots=True)
class EdgeEvidence:
    edge: GraphEdge
    source: GraphNode
    target: GraphNode
    spans: list[EvidenceSpan]


@dataclass(frozen=True, slots=True)
class EdgeEvidenceView:
    projection: ProjectionVersion
    items: list[EdgeEvidence]
    # Requested edges that are not in the current build or not in the caller's scope.
    missing: list[UUID]


@dataclass(frozen=True, slots=True)
class SemanticView:
    embedder: EmbedderIdentity
    explained_variance: list[float]
    papers_total: int
    points: list[SemanticPoint]
    # Why nothing could be placed, when nothing was.
    skipped: str | None


class SceneService:
    def __init__(
        self, uow: UnitOfWorkFactory, index: ChunkIndex, embedder: EmbedderIdentity
    ) -> None:
        self._uow = uow
        self._index = index
        self._embedder = embedder

    @staticmethod
    def _projection(uow: UnitOfWork, workspace_id: UUID) -> ProjectionVersion:
        projection = uow.graph.projection(workspace_id)
        if projection is None:
            raise NotFoundError("graph projection", workspace_id)
        return projection

    # ------------------------------------------------------------------------- scene
    def scene(
        self,
        principal: Principal,
        workspace_id: UUID,
        options: SceneOptions,
        *,
        project_id: UUID | None = None,
    ) -> SceneView:
        with self._uow.begin(principal.tenant_id) as uow:
            papers = GraphService.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            scene = build_scene(
                uow.graph.all_nodes(projection.id),
                uow.graph.all_edges(projection.id),
                options,
                GraphFilter(papers),
            )
            index = uow.graphrag.current_index(workspace_id)
            memberships: dict[UUID, list[UUID]] = {}
            communities: list[SceneCommunity] = []
            if index is not None:
                memberships, communities = self._communities(uow, index.id, workspace_id, scene)
            return SceneView(
                projection=projection,
                options=options,
                scene=scene,
                memberships=memberships,
                communities=communities,
                community_index_version=index.version if index else None,
                community_index_stale=index is not None
                and (index.stale_since is not None or index.projection_version_id != projection.id),
            )

    @staticmethod
    def _communities(
        uow: UnitOfWork, index_id: UUID, workspace_id: UUID, scene: Scene
    ) -> tuple[dict[UUID, list[UUID]], list[SceneCommunity]]:
        by_key: dict[NodeKey, UUID] = {}
        for item in scene.nodes:
            member_type = _MEMBER_TYPES.get(item.node.node_type)
            if member_type is not None:
                by_key[NodeKey(member_type, item.node.canonical_id)] = item.node.id
        holding = uow.graphrag.communities_holding(index_id, list(by_key))
        found = uow.graphrag.communities_by_id(workspace_id, list(holding))
        memberships: dict[UUID, list[UUID]] = defaultdict(list)
        ordered = sorted(found.values(), key=lambda c: (c.level, c.ordinal, str(c.id)))
        for community in ordered:
            for key in sorted(holding[community.id]):
                memberships[by_key[key]].append(community.id)
        return dict(memberships), [
            SceneCommunity(community, len(holding[community.id])) for community in ordered
        ]

    # ---------------------------------------------------------------------- evidence
    def edge_evidence(
        self,
        principal: Principal,
        workspace_id: UUID,
        edge_ids: Collection[UUID],
        *,
        project_id: UUID | None = None,
    ) -> EdgeEvidenceView:
        """Graph edges with both of their nodes and the evidence spans they rest on."""
        wanted = list(dict.fromkeys(edge_ids))
        if not 1 <= len(wanted) <= MAX_EVIDENCE_EDGES:
            raise InvalidInputError(f"name 1..{MAX_EVIDENCE_EDGES} edges")
        with self._uow.begin(principal.tenant_id) as uow:
            papers = GraphService.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            scope = GraphFilter(papers)
            edges = uow.graph.get_edges(projection.id, wanted)
            nodes = uow.graph.get_nodes(
                projection.id,
                {e.source_node_id for e in edges.values()}
                | {e.target_node_id for e in edges.values()},
            )
            shown: list[tuple[GraphEdge, GraphNode, GraphNode, tuple[UUID, ...]]] = []
            missing: list[UUID] = []
            for edge_id in wanted:
                edge = edges.get(edge_id)
                source = nodes.get(edge.source_node_id) if edge else None
                target = nodes.get(edge.target_node_id) if edge else None
                if (
                    edge is None
                    or source is None
                    or target is None
                    or not scope.allows_edge(edge)
                    or not scope.allows_node(source)
                    or not scope.allows_node(target)
                ):
                    missing.append(edge_id)
                    continue
                shown.append((edge, source, target, edge_spans(edge)[:MAX_QUOTES]))
            spans = uow.library.get_spans(workspace_id, {span for *_, ids in shown for span in ids})
            items = [
                EdgeEvidence(edge, source, target, [spans[s] for s in ids if s in spans])
                for edge, source, target, ids in shown
            ]
            return EdgeEvidenceView(projection, items, missing)

    # ---------------------------------------------------------------------- semantic
    def semantic_layout(
        self, principal: Principal, workspace_id: UUID, *, project_id: UUID | None = None
    ) -> SemanticView:
        """Three coordinates per paper from the mean vector of its latest version's chunks."""
        with self._uow.begin(principal.tenant_id) as uow:
            papers = GraphService.papers_in_scope(uow, principal, workspace_id, project_id)
            if papers is None:
                papers = frozenset(
                    paper.id
                    for paper in uow.library.list_papers(workspace_id, MAX_SEMANTIC_PAPERS + 1, 0)
                )
            chosen = sorted(papers)[:MAX_SEMANTIC_PAPERS]
            latest = uow.library.latest_versions(workspace_id, chosen) if chosen else {}

        def skipped(reason: str) -> SemanticView:
            return SemanticView(self._embedder, [0.0, 0.0, 0.0], len(papers), [], reason)

        if len(latest) < 3:
            return skipped("a map needs at least three papers with a version")
        if not self._index.reachable():
            return skipped("the search index cannot be reached")
        scope = IndexScope(principal.tenant_id, workspace_id)
        try:
            vectors = self._index.paper_vectors(scope, [v.id for v in latest.values()])
        except UnavailableError:
            return skipped("the search index cannot be reached")
        by_paper = {
            paper_id: vectors[version.id]
            for paper_id, version in latest.items()
            if version.id in vectors
        }
        if len(by_paper) < 3:
            return skipped("fewer than three papers have indexed text")
        found = project(by_paper)
        return SemanticView(
            self._embedder, found.explained_variance, len(papers), found.points, None
        )
