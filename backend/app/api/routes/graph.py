"""Knowledge graph: traversal, citation graph, relationships, citations and entity merges."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api import schemas
from app.api.dependencies import GraphDep, PrincipalDep, SceneDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.application.graph.scene import (
    MAX_EVIDENCE_EDGES,
    EdgeEvidence,
    SceneView,
)
from app.application.graph.service import CitationDirection, EntityPaper, RelationshipRecord
from app.domain.extraction.models import Entity
from app.domain.graph.models import (
    MAX_DEPTH,
    MAX_EDGES,
    MAX_NODES,
    MAX_PATH_DEPTH,
    Citation,
    GraphEdge,
    GraphNode,
    Subgraph,
    TraversalLimits,
)
from app.domain.graph.scene import (
    DEFAULT_SCENE_NODES,
    MAX_FOCUS_DEPTH,
    MAX_SCENE_NODES,
    SceneGranularity,
    SceneOptions,
)
from app.domain.library.models import EvidenceSpan
from app.domain.vocabulary import EntityType, Predicate, RefType, ReviewStatus

router = APIRouter(
    route_class=GuardedRoute, prefix="/workspaces/{workspace_id}", tags=["knowledge graph"]
)

ProjectScope = Annotated[
    UUID | None,
    Query(description="Limit the graph to the papers selected into this project."),
]
Predicates = Annotated[list[str] | None, Query(alias="predicate", max_length=100)]
Statuses = Annotated[list[ReviewStatus] | None, Query(alias="review_status", max_length=100)]


def _node(node: GraphNode, depth: int | None = None) -> schemas.GraphNode:
    return schemas.GraphNode(
        id=node.id,
        node_type=node.node_type,
        canonical_id=node.canonical_id,
        label=node.label,
        paper_id=node.paper_id,
        properties=dict(node.properties),
        depth=depth,
    )


def _edge(edge: GraphEdge) -> schemas.GraphEdge:
    return schemas.GraphEdge(
        id=edge.id,
        predicate=edge.predicate.value,
        source_node_id=edge.source_node_id,
        target_node_id=edge.target_node_id,
        basis=edge.basis,
        review_status=edge.review_status,
        relationship_id=edge.relationship_id,
        citation_id=edge.citation_id,
        record_type=edge.record_type,
        record_id=edge.record_id,
        paper_id=edge.paper_id,
        qualifiers=dict(edge.qualifiers),
        evidence_span_ids=list(edge.evidence_span_ids),
    )


def _subgraph(found: Subgraph, version: int) -> schemas.Subgraph:
    return schemas.Subgraph(
        projection_version=version,
        nodes=[_node(node, found.depth.get(node.id)) for node in found.nodes],
        edges=[_edge(edge) for edge in found.edges],
        truncated=found.truncated,
    )


def _relationship(record: RelationshipRecord) -> schemas.Relationship:
    item = record.relationship
    return schemas.Relationship(
        id=item.id,
        subject_type=item.subject_type,
        subject_id=item.subject_id,
        subject_label=record.subject_label,
        predicate=item.predicate,
        object_type=item.object_type,
        object_id=item.object_id,
        object_label=record.object_label,
        qualifiers=dict(item.qualifiers),
        basis=item.basis,
        inference_rule=item.inference_rule,
        inference_inputs=dict(item.inference_inputs) if item.inference_inputs else None,
        review_status=item.review_status,
        reviewer_id=item.reviewer_id,
        origin=item.origin,
        extraction_run_id=item.extraction_run_id,
        paper_version_id=item.paper_version_id,
        derivation=item.derivation,
        created_at=item.created_at,
        row_version=item.row_version,
        evidence=[schemas.EvidenceLink.model_validate(link) for link in record.evidence],
    )


def _citation(item: Citation, mentions: list[UUID]) -> schemas.Citation:
    return schemas.Citation(
        id=item.id,
        citing_paper_version_id=item.citing_paper_version_id,
        ordinal=item.ordinal,
        label=item.label,
        raw_reference_text=item.raw_reference_text,
        parsed_reference=dict(item.parsed_reference) if item.parsed_reference else None,
        resolved_paper_id=item.resolved_paper_id,
        resolution=dict(item.resolution) if item.resolution else None,
        reference_entry_span_id=item.reference_entry_span_id,
        mention_span_ids=mentions,
    )


def _entity(entity: Entity) -> schemas.EntitySummary:
    return schemas.EntitySummary.model_validate(entity)


def _entity_paper(item: EntityPaper) -> schemas.EntityPaper:
    return schemas.EntityPaper(
        paper=_node(item.paper),
        predicates=list(item.predicates),
        evidence_span_ids=item.evidence_span_ids,
        edges=[_edge(edge) for edge in item.edges],
    )


QUOTE_CHARS = 600


def _scene(view: SceneView) -> schemas.GraphScene:
    scene = view.scene
    return schemas.GraphScene(
        projection_version=view.projection.version,
        built_at=view.projection.built_at,
        granularity=view.options.granularity,
        focus_node_id=scene.focus_node_id,
        nodes=[
            schemas.SceneNode(
                id=item.node.id,
                kind=item.kind,
                node_type=item.node.node_type,
                canonical_id=item.node.canonical_id,
                label=item.node.label,
                paper_id=item.node.paper_id,
                year=item.year,
                first_year=item.first_year,
                venue=item.venue,
                retracted=item.retracted,
                degree=item.degree,
                community_ids=view.memberships.get(item.node.id, []),
            )
            for item in scene.nodes
        ],
        edges=[
            schemas.SceneEdge(
                id=edge.id,
                source=edge.source,
                target=edge.target,
                predicate=edge.predicate,
                structural=edge.structural,
                weight=edge.weight,
                evidence_count=edge.evidence_count,
                review_statuses=dict(edge.review_statuses),
                graph_edge_ids=list(edge.graph_edge_ids),
            )
            for edge in scene.edges
        ],
        communities=[
            schemas.SceneCommunity(
                id=item.community.id,
                level=item.community.level,
                title=item.community.title,
                parent_id=item.community.parent_id,
                size=item.size,
            )
            for item in view.communities
        ],
        community_index_version=view.community_index_version,
        community_index_stale=view.community_index_stale,
        truncated=scene.truncated,
        total_nodes=scene.total_nodes,
        total_edges=scene.total_edges,
    )


def _quote(span: EvidenceSpan) -> schemas.EvidenceQuote:
    text = span.exact_text
    cut = len(text) > QUOTE_CHARS
    return schemas.EvidenceQuote(
        span_id=span.id,
        paper_version_id=span.paper_version_id,
        page_start=span.page_start,
        page_end=span.page_end,
        span_kind=span.span_kind,
        text=f"{text[: QUOTE_CHARS - 1].rstrip()}…" if cut else text,
        truncated=cut,
    )


def _edge_evidence(item: EdgeEvidence) -> schemas.GraphEdgeEvidence:
    return schemas.GraphEdgeEvidence(
        edge=_edge(item.edge),
        source=_node(item.source),
        target=_node(item.target),
        quotes=[_quote(span) for span in item.spans],
    )


# ------------------------------------------------------------------------ the graph
@router.get("/graph", operation_id="getGraphStatus", responses=ERROR_RESPONSES)
def get_graph_status(
    workspace_id: UUID, principal: PrincipalDep, graph: GraphDep
) -> schemas.GraphStatus:
    """The current build of the workspace's knowledge graph and what it holds."""
    found = graph.status(principal, workspace_id)
    projection = found.projection
    return schemas.GraphStatus(
        projection_version=projection.version if projection else None,
        projection_status=projection.status if projection else None,
        built_at=projection.built_at if projection else None,
        details=dict(projection.details) if projection else {},
        node_counts=found.counts["nodes"],
        edge_counts=found.counts["edges"],
    )


def _version(graph: GraphDep, principal: PrincipalDep, workspace_id: UUID) -> int:
    projection = graph.status(principal, workspace_id).projection
    return projection.version if projection else 0


@router.get("/graph/nodes", operation_id="searchGraphNodes", responses=ERROR_RESPONSES)
def search_graph_nodes(
    workspace_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    q: Annotated[str | None, Query(max_length=200)] = None,
    node_type: RefType | None = None,
    entity_type: EntityType | None = None,
    project_id: ProjectScope = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> schemas.GraphNodeList:
    """Nodes whose label contains ``q``: where to start a traversal."""
    items = graph.search(
        principal, workspace_id, text=q, node_type=node_type, entity_type=entity_type,
        project_id=project_id, limit=limit,
    )  # fmt: skip
    return schemas.GraphNodeList(
        projection_version=_version(graph, principal, workspace_id),
        items=[_node(node) for node in items],
    )


@router.get(
    "/graph/nodes/{node_id}/neighborhood",
    operation_id="getGraphNeighborhood",
    responses=ERROR_RESPONSES,
)
def get_graph_neighborhood(
    workspace_id: UUID,
    node_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    depth: Annotated[int, Query(ge=1, le=MAX_DEPTH)] = 1,
    max_nodes: Annotated[int, Query(ge=1, le=MAX_NODES)] = 100,
    max_edges: Annotated[int, Query(ge=1, le=MAX_EDGES)] = 300,
    predicates: Predicates = None,
    review_statuses: Statuses = None,
    project_id: ProjectScope = None,
) -> schemas.Subgraph:
    """The nodes and edges within ``depth`` hops of a node, edges followed either way.

    Bounded by ``max_nodes`` and ``max_edges``; ``truncated`` says when a bound was reached.
    Structural edges have no review status and pass any ``review_status`` filter.
    """
    found = graph.neighborhood(
        principal, workspace_id, node_id,
        limits=TraversalLimits(depth=depth, max_nodes=max_nodes, max_edges=max_edges),
        predicates=predicates or (), review_statuses=review_statuses or (),
        project_id=project_id,
    )  # fmt: skip
    return _subgraph(found, _version(graph, principal, workspace_id))


@router.get("/graph/paths", operation_id="findGraphPaths", responses=ERROR_RESPONSES)
def find_graph_paths(
    workspace_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    source: UUID,
    target: UUID,
    max_depth: Annotated[int, Query(ge=1, le=MAX_PATH_DEPTH)] = 3,
    limit: Annotated[int, Query(ge=1, le=20)] = 5,
    predicates: Predicates = None,
    project_id: ProjectScope = None,
) -> schemas.GraphPathList:
    """The shortest paths between two nodes, up to ``max_depth`` edges long."""
    found = graph.paths(
        principal, workspace_id, source, target, max_depth=max_depth, limit=limit,
        predicates=predicates or (), project_id=project_id,
    )  # fmt: skip
    return schemas.GraphPathList(
        projection_version=_version(graph, principal, workspace_id),
        paths=[
            schemas.GraphPath(
                length=path.length,
                nodes=[_node(node) for node in path.nodes],
                edges=[_edge(edge) for edge in path.edges],
            )
            for path in found.paths
        ],
        truncated=found.truncated,
    )


@router.get("/graph/scene", operation_id="getGraphScene", responses=ERROR_RESPONSES)
def get_graph_scene(
    workspace_id: UUID,
    principal: PrincipalDep,
    scenes: SceneDep,
    project_id: ProjectScope = None,
    granularity: SceneGranularity = SceneGranularity.RESEARCH,
    include_rejected: bool = False,
    limit: Annotated[int, Query(ge=1, le=MAX_SCENE_NODES)] = DEFAULT_SCENE_NODES,
    focus_node_id: Annotated[
        UUID | None,
        Query(description="Keep only the nodes within ``depth`` hops of this node's anchor."),
    ] = None,
    depth: Annotated[int, Query(ge=1, le=MAX_FOCUS_DEPTH)] = 2,
) -> schemas.GraphScene:
    """The current graph build shaped to be drawn: nodes, folded edges and communities.

    At ``research`` granularity the versions, experiments, results and claims of a paper are
    anchored to the paper, and edges between the same two nodes with the same predicate are
    folded into one; ``records`` keeps every node. Rejected statements are left out unless
    ``include_rejected``. When there are more than ``limit`` nodes the best connected are kept
    and ``truncated`` is set. Every edge names the graph edges it stands for.
    """
    options = SceneOptions(
        granularity=granularity,
        include_rejected=include_rejected,
        limit=limit,
        focus_node_id=focus_node_id,
        depth=depth,
    )
    return _scene(scenes.scene(principal, workspace_id, options, project_id=project_id))


@router.get("/graph/scene/semantic", operation_id="getSemanticLayout", responses=ERROR_RESPONSES)
def get_semantic_layout(
    workspace_id: UUID,
    principal: PrincipalDep,
    scenes: SceneDep,
    project_id: ProjectScope = None,
) -> schemas.SemanticLayout:
    """Three coordinates per paper from the vectors of its text (principal components).

    Nearness on this map is nearness of vectors, not a finding: with ``lexical`` basis it means
    shared wording. ``skipped`` says why no paper could be placed.
    """
    found = scenes.semantic_layout(principal, workspace_id, project_id=project_id)
    return schemas.SemanticLayout(
        embedder=f"{found.embedder.provider}/{found.embedder.model}@{found.embedder.version}",
        basis="lexical" if found.embedder.lexical else "embedding",
        explained_variance=found.explained_variance,
        papers_total=found.papers_total,
        points=[
            schemas.SemanticPoint(paper_id=p.paper_id, x=p.x, y=p.y, z=p.z) for p in found.points
        ],
        skipped=found.skipped,
    )


@router.get("/graph/edges/evidence", operation_id="getGraphEdgeEvidence", responses=ERROR_RESPONSES)
def get_graph_edge_evidence(
    workspace_id: UUID,
    principal: PrincipalDep,
    scenes: SceneDep,
    edge_id: Annotated[list[UUID], Query(min_length=1, max_length=MAX_EVIDENCE_EDGES)],
    project_id: ProjectScope = None,
) -> schemas.GraphEdgeEvidenceList:
    """Graph edges with their two nodes and the quoted spans of their evidence.

    Takes the ``graph_edge_ids`` of scene edges; ids not in the current build or outside the
    caller's scope are listed in ``missing``.
    """
    found = scenes.edge_evidence(principal, workspace_id, edge_id, project_id=project_id)
    return schemas.GraphEdgeEvidenceList(
        projection_version=found.projection.version,
        items=[_edge_evidence(item) for item in found.items],
        missing=found.missing,
    )


@router.get(
    "/papers/{paper_id}/citation-graph",
    operation_id="getCitationGraph",
    responses=ERROR_RESPONSES,
)
def get_citation_graph(
    workspace_id: UUID,
    paper_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    direction: CitationDirection = CitationDirection.CITES,
    depth: Annotated[int, Query(ge=1, le=MAX_DEPTH)] = 1,
    max_nodes: Annotated[int, Query(ge=1, le=MAX_NODES)] = 200,
    project_id: ProjectScope = None,
) -> schemas.Subgraph:
    """Papers this paper cites (``cites``) or that cite it (``cited_by``), hop by hop.

    A citation leaves the citing paper's version node; that node's ``paper_id`` names its
    paper. Only citations resolved to a paper of the workspace are in the graph.
    """
    found = graph.citations(
        principal, workspace_id, paper_id, direction=direction, depth=depth,
        project_id=project_id, max_nodes=max_nodes,
    )  # fmt: skip
    return _subgraph(found, _version(graph, principal, workspace_id))


@router.get(
    "/entities/{entity_id}/papers", operation_id="listEntityPapers", responses=ERROR_RESPONSES
)
def list_entity_papers(
    workspace_id: UUID,
    entity_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    predicates: Predicates = None,
    project_id: ProjectScope = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 100,
) -> schemas.EntityPaperList:
    """Papers related to an entity (a method, dataset, metric, researcher...), with how.

    For example the papers that use a dataset, propose a method or report a metric, each with
    the edges that relate it and their evidence spans.
    """
    items = graph.entity_papers(
        principal, workspace_id, entity_id, predicates=predicates or (),
        project_id=project_id, limit=limit,
    )  # fmt: skip
    return schemas.EntityPaperList(
        projection_version=_version(graph, principal, workspace_id),
        items=[_entity_paper(item) for item in items],
    )


# -------------------------------------------------------------- canonical records
@router.get("/relationships", operation_id="listRelationships", responses=ERROR_RESPONSES)
def list_relationships(
    workspace_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    review_status: ReviewStatus | None = None,
    predicate: Predicate | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
) -> schemas.RelationshipList:
    """The workspace's relationships, newest first.

    ``review_status=proposed`` lists the relationships waiting for a person's review.
    """
    items = graph.list_relationships(
        principal,
        workspace_id,
        review_status=review_status,
        predicate=predicate,
        limit=limit,
        offset=offset,
    )
    return schemas.RelationshipList(items=[_relationship(item) for item in items])


@router.get(
    "/relationships/{relationship_id}", operation_id="getRelationship", responses=ERROR_RESPONSES
)
def get_relationship(
    workspace_id: UUID, relationship_id: UUID, principal: PrincipalDep, graph: GraphDep
) -> schemas.Relationship:
    """A relationship with its basis, its provenance and its evidence links."""
    return _relationship(graph.relationship(principal, workspace_id, relationship_id))


@router.post(
    "/relationships/{relationship_id}/review",
    operation_id="reviewRelationship",
    responses=ERROR_RESPONSES,
)
def review_relationship(
    workspace_id: UUID,
    relationship_id: UUID,
    body: schemas.RelationshipReview,
    principal: PrincipalDep,
    graph: GraphDep,
) -> schemas.Relationship:
    """Confirm, dispute, reject or reopen a relationship (ontology §5.2).

    Needs the review permission; disputing or rejecting needs a reason. The decision is kept
    as a review record and in the audit trail, and the graph edge follows it.
    """
    graph.review_relationship(
        principal, workspace_id, relationship_id, to_status=body.to_status, reason=body.reason
    )
    return _relationship(graph.relationship(principal, workspace_id, relationship_id))


@router.get(
    "/paper-versions/{paper_version_id}/relationships",
    operation_id="listVersionRelationships",
    responses=ERROR_RESPONSES,
)
def list_version_relationships(
    workspace_id: UUID, paper_version_id: UUID, principal: PrincipalDep, graph: GraphDep
) -> schemas.RelationshipList:
    """Relationships derived from one paper version."""
    items = graph.version_relationships(principal, workspace_id, paper_version_id)
    return schemas.RelationshipList(items=[_relationship(item) for item in items])


@router.get(
    "/paper-versions/{paper_version_id}/citations",
    operation_id="listVersionCitations",
    responses=ERROR_RESPONSES,
)
def list_version_citations(
    workspace_id: UUID, paper_version_id: UUID, principal: PrincipalDep, graph: GraphDep
) -> schemas.CitationList:
    """The reference list of a paper version, each entry with where it was resolved to and
    the sentences that cite it."""
    items = graph.version_citations(principal, workspace_id, paper_version_id)
    return schemas.CitationList(items=[_citation(item, spans) for item, spans in items])


# ------------------------------------------------------------------------ entities
@router.get(
    "/entity-merge-candidates", operation_id="listMergeCandidates", responses=ERROR_RESPONSES
)
def list_merge_candidates(
    workspace_id: UUID,
    principal: PrincipalDep,
    graph: GraphDep,
    entity_type: EntityType | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> schemas.MergeCandidateList:
    """Entities that look like duplicates of one another. Nothing is merged automatically."""
    items = graph.merge_candidates(principal, workspace_id, entity_type=entity_type, limit=limit)
    return schemas.MergeCandidateList(
        items=[
            schemas.MergeCandidate(
                entity=_entity(item.entity), other=_entity(item.other), reason=item.reason
            )
            for item in items
        ]
    )


@router.post(
    "/entities/{entity_id}/merge",
    operation_id="mergeEntity",
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def merge_entity(
    workspace_id: UUID,
    entity_id: UUID,
    body: schemas.EntityMergeRequest,
    principal: PrincipalDep,
    graph: GraphDep,
) -> schemas.EntityMergeEvent:
    """Merge this entity into ``target_entity_id``. Needs the review permission.

    Nothing is deleted or rewritten: the entity is marked merged and every reader follows it to
    the target, so the merge can be undone with its event.
    """
    event = graph.merge(principal, workspace_id, entity_id, body.target_entity_id,
                        reason=body.reason)  # fmt: skip
    return schemas.EntityMergeEvent.model_validate(event)


@router.post(
    "/entity-merges/{event_id}/revert",
    operation_id="revertEntityMerge",
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def revert_entity_merge(
    workspace_id: UUID,
    event_id: UUID,
    body: schemas.MergeRevertRequest,
    principal: PrincipalDep,
    graph: GraphDep,
) -> schemas.EntityMergeEvent:
    """Undo a merge. The returned event records the undoing and points at the merge."""
    event = graph.revert_merge(principal, workspace_id, event_id, reason=body.reason)
    return schemas.EntityMergeEvent.model_validate(event)


@router.get(
    "/entities/{entity_id}/history", operation_id="getEntityHistory", responses=ERROR_RESPONSES
)
def get_entity_history(
    workspace_id: UUID, entity_id: UUID, principal: PrincipalDep, graph: GraphDep
) -> schemas.EntityHistory:
    """An entity's status, aliases, and every merge into or out of it, oldest first."""
    found = graph.entity_history(principal, workspace_id, entity_id)
    return schemas.EntityHistory(
        entity=_entity(found.entity),
        aliases=found.aliases,
        merges=[schemas.EntityMergeEvent.model_validate(e) for e in found.events],
    )
