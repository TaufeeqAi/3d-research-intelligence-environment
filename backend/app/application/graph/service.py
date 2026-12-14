"""Use cases of the knowledge graph: traversal, citations, entity merges and relationship review.

Every query is scoped to the caller's workspace by the unit of work (row-level security) and,
when a project is named, to the papers selected into that project. Traversals are bounded in
depth, nodes and edges (ADR-008) and say when they were cut short.
"""

from collections import defaultdict
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.claims.models import can_transition
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
)
from app.domain.common.ids import new_id
from app.domain.extraction.models import Entity, EvidenceLink
from app.domain.extraction.verification import name_key
from app.domain.graph.models import (
    MAX_PATH_DEPTH,
    Citation,
    EntityMergeEvent,
    GraphEdge,
    GraphFilter,
    GraphNode,
    GraphPath,
    HumanReview,
    Relationship,
    Subgraph,
    TraversalLimits,
    node_id,
)
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.retrieval.records import ProjectionVersion
from app.domain.vocabulary import (
    ActorKind,
    EntityStatus,
    EntityType,
    Predicate,
    RefType,
    ReviewStatus,
    StructuralPredicate,
)

MAX_SEARCH = 100
MAX_PATHS = 20
PATH_EDGE_BUDGET = 2000
_REASON_REQUIRED = frozenset({ReviewStatus.DISPUTED, ReviewStatus.REJECTED})
_STALE = "the record changed since it was read; reload it and try again"


class CitationDirection(StrEnum):
    CITES = "cites"  # what the paper cites
    CITED_BY = "cited_by"  # who cites the paper


@dataclass(frozen=True, slots=True)
class GraphStatus:
    projection: ProjectionVersion | None
    counts: dict[str, dict[str, int]]


@dataclass(frozen=True, slots=True)
class PathResult:
    paths: list[GraphPath]
    truncated: bool


@dataclass(frozen=True, slots=True)
class EntityPaper:
    paper: GraphNode
    predicates: tuple[str, ...]
    edges: tuple[GraphEdge, ...]

    @property
    def evidence_span_ids(self) -> list[UUID]:
        seen: dict[UUID, None] = {}
        for edge in self.edges:
            for span in edge.evidence_span_ids:
                seen.setdefault(span)
        return list(seen)


@dataclass(frozen=True, slots=True)
class RelationshipRecord:
    """A relationship with its evidence links and the names of what it connects.

    A label is None when the record it names cannot be found by the caller's means (a
    claim or result outside the current graph build); the identifiers are always present.
    """

    relationship: Relationship
    evidence: list[EvidenceLink]
    subject_label: str | None
    object_label: str | None


@dataclass(frozen=True, slots=True)
class MergeCandidate:
    entity: Entity
    other: Entity
    reason: str


@dataclass(frozen=True, slots=True)
class EntityHistory:
    entity: Entity
    aliases: list[str]
    events: list[EntityMergeEvent]


class GraphService:
    def __init__(self, uow: UnitOfWorkFactory, *, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._clock = clock

    # ------------------------------------------------------------------- helpers
    @staticmethod
    def papers_in_scope(
        uow: UnitOfWork, principal: Principal, workspace_id: UUID, project_id: UUID | None
    ) -> frozenset[UUID] | None:
        """Check the caller may read the workspace; the papers of the project, if one is named
        (None means the whole workspace)."""
        open_workspace(uow, principal, workspace_id, Permission.READ)
        if project_id is None:
            return None
        if uow.identity.get_project(workspace_id, project_id) is None:
            raise NotFoundError("project", project_id)
        return frozenset(paper.id for paper in uow.identity.list_project_papers(project_id))

    @staticmethod
    def _projection(uow: UnitOfWork, workspace_id: UUID) -> ProjectionVersion:
        projection = uow.graph.projection(workspace_id)
        if projection is None:
            raise NotFoundError("graph projection", workspace_id)
        return projection

    @staticmethod
    def _node(
        uow: UnitOfWork, projection: ProjectionVersion, node_id: UUID, scope: GraphFilter
    ) -> GraphNode:
        node = uow.graph.get_nodes(projection.id, [node_id]).get(node_id)
        if node is None or not scope.allows_node(node):
            raise NotFoundError("graph node", node_id)
        return node

    # --------------------------------------------------------------------- reads
    def status(self, principal: Principal, workspace_id: UUID) -> GraphStatus:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            projection = uow.graph.projection(workspace_id)
            counts = uow.graph.counts(projection.id) if projection else {"nodes": {}, "edges": {}}
            return GraphStatus(projection, counts)

    def search(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        text: str | None = None,
        node_type: RefType | None = None,
        entity_type: EntityType | None = None,
        project_id: UUID | None = None,
        limit: int = 20,
    ) -> list[GraphNode]:
        if not 1 <= limit <= MAX_SEARCH:
            raise InvalidInputError(f"limit must be 1..{MAX_SEARCH}")
        with self._uow.begin(principal.tenant_id) as uow:
            papers = self.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            return uow.graph.search_nodes(
                projection.id,
                text=text.strip() if text and text.strip() else None,
                node_type=node_type,
                entity_type=entity_type,
                paper_ids=papers,
                limit=limit,
            )

    def neighborhood(
        self,
        principal: Principal,
        workspace_id: UUID,
        node_id: UUID,
        *,
        limits: TraversalLimits,
        predicates: Collection[str] = (),
        review_statuses: Collection[ReviewStatus] = (),
        project_id: UUID | None = None,
    ) -> Subgraph:
        _check_predicates(predicates)
        with self._uow.begin(principal.tenant_id) as uow:
            papers = self.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            scope = GraphFilter(papers, frozenset(predicates), frozenset(review_statuses))
            start = self._node(uow, projection, node_id, scope)
            return expand(uow, projection, [start], scope, limits)

    def paths(
        self,
        principal: Principal,
        workspace_id: UUID,
        source_id: UUID,
        target_id: UUID,
        *,
        max_depth: int = 3,
        limit: int = 5,
        predicates: Collection[str] = (),
        project_id: UUID | None = None,
    ) -> PathResult:
        """Shortest paths between two nodes, edges followed in either direction."""
        if not 1 <= max_depth <= MAX_PATH_DEPTH:
            raise InvalidInputError(f"max_depth must be 1..{MAX_PATH_DEPTH}")
        if not 1 <= limit <= MAX_PATHS:
            raise InvalidInputError(f"limit must be 1..{MAX_PATHS}")
        _check_predicates(predicates)
        with self._uow.begin(principal.tenant_id) as uow:
            papers = self.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            scope = GraphFilter(papers, frozenset(predicates))
            source = self._node(uow, projection, source_id, scope)
            target = self._node(uow, projection, target_id, scope)
            return shortest_paths(uow, projection, source, target, scope, max_depth, limit)

    def citations(
        self,
        principal: Principal,
        workspace_id: UUID,
        paper_id: UUID,
        *,
        direction: CitationDirection,
        depth: int = 1,
        project_id: UUID | None = None,
        max_nodes: int = 200,
    ) -> Subgraph:
        """Papers a paper cites (or that cite it), following citations up to ``depth`` hops."""
        limits = TraversalLimits(depth=depth, max_nodes=max_nodes, max_edges=max_nodes * 4)
        with self._uow.begin(principal.tenant_id) as uow:
            papers = self.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            scope = GraphFilter(
                papers,
                frozenset({Predicate.CITES.value, StructuralPredicate.HAS_VERSION.value}),
            )
            start = uow.graph.find_nodes(projection.id, RefType.PAPER, [paper_id]).get(paper_id)
            if start is None or not scope.allows_node(start):
                raise NotFoundError("paper", paper_id)
            return _citation_walk(uow, projection, start, scope, direction, limits)

    def entity_papers(
        self,
        principal: Principal,
        workspace_id: UUID,
        entity_id: UUID,
        *,
        predicates: Collection[str] = (),
        project_id: UUID | None = None,
        limit: int = 100,
    ) -> list[EntityPaper]:
        """Papers related to an entity, with the edges that relate them and their evidence."""
        _check_predicates(predicates)
        with self._uow.begin(principal.tenant_id) as uow:
            papers = self.papers_in_scope(uow, principal, workspace_id, project_id)
            projection = self._projection(uow, workspace_id)
            merged = uow.graph.merged_entities(workspace_id)
            canonical = merged.get(entity_id, entity_id)
            node = uow.graph.find_nodes(projection.id, RefType.ENTITY, [canonical]).get(canonical)
            if node is None:
                raise NotFoundError("entity", entity_id)
            scope = GraphFilter(papers, frozenset(predicates))
            edges = uow.graph.edges_at(projection.id, [node.id], scope, limit=2000)
            by_paper: dict[UUID, list[GraphEdge]] = defaultdict(list)
            for edge in edges:
                if edge.paper_id is not None:
                    by_paper[edge.paper_id].append(edge)
            nodes = uow.graph.find_nodes(projection.id, RefType.PAPER, list(by_paper))
            found = [
                EntityPaper(
                    nodes[paper_id],
                    tuple(sorted({edge.predicate.value for edge in found_edges})),
                    tuple(found_edges),
                )
                for paper_id, found_edges in by_paper.items()
                if paper_id in nodes
            ]
            found.sort(key=lambda item: (-len(item.predicates), item.paper.label))
            return found[:limit]

    # ----------------------------------------------------------- canonical reads
    @staticmethod
    def _records(
        uow: UnitOfWork, workspace_id: UUID, items: Sequence[Relationship]
    ) -> list[RelationshipRecord]:
        links: dict[UUID, list[EvidenceLink]] = defaultdict(list)
        for link in uow.extraction.list_links("relationship_evidence", [r.id for r in items]):
            links[link.owner_id].append(link)
        refs: dict[RefType, set[UUID]] = defaultdict(set)
        for item in items:
            refs[item.subject_type].add(item.subject_id)
            refs[item.object_type].add(item.object_id)
        labels: dict[tuple[RefType, UUID], str] = {}
        for entity_id, entity in uow.extraction.get_entities(refs[RefType.ENTITY]).items():
            labels[(RefType.ENTITY, entity_id)] = entity.canonical_name
        for paper_id, title in uow.library.paper_titles(workspace_id, refs[RefType.PAPER]).items():
            labels[(RefType.PAPER, paper_id)] = title
        for version, paper in uow.library.describe_versions(
            workspace_id, refs[RefType.PAPER_VERSION]
        ):
            labels[(RefType.PAPER_VERSION, version.id)] = f"{paper.title} ({version.version_label})"
        # Claims, experiments and results are named as the current graph build names them.
        projection = uow.graph.projection(workspace_id)
        if projection is not None:
            for ref_type in (RefType.CLAIM, RefType.EXPERIMENT, RefType.RESULT):
                if refs[ref_type]:
                    found = uow.graph.find_nodes(projection.id, ref_type, refs[ref_type])
                    for canonical, node in found.items():
                        labels[(ref_type, canonical)] = node.label
        return [
            RelationshipRecord(
                relationship=item,
                evidence=links.get(item.id, []),
                subject_label=labels.get((item.subject_type, item.subject_id)),
                object_label=labels.get((item.object_type, item.object_id)),
            )
            for item in items
        ]

    def relationship(
        self, principal: Principal, workspace_id: UUID, relationship_id: UUID
    ) -> RelationshipRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            relationship = uow.graph.get_relationship(workspace_id, relationship_id)
            if relationship is None:
                raise NotFoundError("relationship", relationship_id)
            return self._records(uow, workspace_id, [relationship])[0]

    def version_relationships(
        self, principal: Principal, workspace_id: UUID, paper_version_id: UUID
    ) -> list[RelationshipRecord]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if uow.library.get_version(workspace_id, paper_version_id) is None:
                raise NotFoundError("paper version", paper_version_id)
            items = uow.graph.list_relationships(workspace_id, paper_version_ids=[paper_version_id])
            return self._records(uow, workspace_id, items)

    def list_relationships(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        review_status: ReviewStatus | None = None,
        predicate: Predicate | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[RelationshipRecord]:
        """The workspace's relationships, newest first. With ``review_status=proposed`` this
        is the queue of relationships waiting for a person."""
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            items = uow.graph.find_relationships(
                workspace_id,
                review_status=review_status,
                predicate=predicate.value if predicate else None,
                limit=limit,
                offset=offset,
            )
            return self._records(uow, workspace_id, items)

    def version_citations(
        self, principal: Principal, workspace_id: UUID, paper_version_id: UUID
    ) -> list[tuple[Citation, list[UUID]]]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if uow.library.get_version(workspace_id, paper_version_id) is None:
                raise NotFoundError("paper version", paper_version_id)
            citations = uow.graph.citations_of([paper_version_id])
            mentions = uow.graph.citation_mentions([c.id for c in citations])
            return [(citation, mentions.get(citation.id, [])) for citation in citations]

    # ------------------------------------------------------------------- review
    def review_relationship(
        self,
        principal: Principal,
        workspace_id: UUID,
        relationship_id: UUID,
        *,
        to_status: ReviewStatus,
        reason: str | None = None,
    ) -> Relationship:
        """Move a relationship through the review lifecycle (ontology §5.2)."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            relationship = uow.graph.get_relationship(workspace_id, relationship_id)
            if relationship is None:
                raise NotFoundError("relationship", relationship_id)
            current = relationship.review_status
            if not can_transition(current, to_status, ActorKind.USER):
                raise InvalidTransitionError(
                    f"a reviewer cannot move a relationship from {current.value} "
                    f"to {to_status.value}"
                )
            note = reason.strip() if reason else None
            if to_status in _REASON_REQUIRED and not note:
                raise InvalidInputError(
                    f"a reason is required to mark a relationship {to_status.value}"
                )
            updated = uow.graph.update_relationship_status(
                relationship, to_status, principal.user_id
            )
            if updated is None:
                raise ConflictError(_STALE)
            uow.graph.add_human_review(
                HumanReview.of_transition(
                    relationship, principal.user_id, current, to_status, note, self._clock()
                )
            )
            uow.activity.record(
                actor=principal,
                action="relationship.reviewed",
                object_type="relationship",
                object_id=relationship.id,
                workspace_id=workspace_id,
                before={"review_status": current.value},
                after={"review_status": to_status.value, "reason": note},
            )
            return updated

    # ------------------------------------------------------------------ entities
    def merge_candidates(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        entity_type: EntityType | None = None,
        limit: int = 50,
    ) -> list[MergeCandidate]:
        """Pairs of active entities that look like one: same comparison key, a shared alias,
        or one is the acronym of the other. Nothing is merged; a person decides."""
        if not 1 <= limit <= 200:
            raise InvalidInputError("limit must be 1..200")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            named = uow.graph.entity_names(workspace_id, [entity_type] if entity_type else None)
        return find_merge_candidates(named)[:limit]

    def merge(
        self,
        principal: Principal,
        workspace_id: UUID,
        source_id: UUID,
        target_id: UUID,
        *,
        reason: str,
    ) -> EntityMergeEvent:
        """Merge ``source`` into ``target``. Nothing is deleted or rewritten: the source is
        marked merged and every reader follows it to the target, so the merge can be undone."""
        note = reason.strip()
        if not note:
            raise InvalidInputError("a merge needs a reason")
        if source_id == target_id:
            raise InvalidInputError("an entity cannot be merged into itself")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            found = uow.extraction.get_entities([source_id, target_id])
            source, target = found.get(source_id), found.get(target_id)
            if source is None or source.workspace_id != workspace_id:
                raise NotFoundError("entity", source_id)
            if target is None or target.workspace_id != workspace_id:
                raise NotFoundError("entity", target_id)
            if source.entity_type is not target.entity_type:
                raise InvalidInputError("only entities of the same type can be merged")
            if source.status is not EntityStatus.ACTIVE or target.status is not EntityStatus.ACTIVE:
                raise InvalidTransitionError("both entities must be active to be merged")
            papers = uow.graph.papers_touching(workspace_id, [source.id, target.id])
            if uow.graph.set_entity_status(source, EntityStatus.MERGED, target.id) is None:
                raise ConflictError(_STALE)
            event = EntityMergeEvent(
                id=new_id(), tenant_id=principal.tenant_id, workspace_id=workspace_id,
                source_entity_id=source.id, target_entity_id=target.id, reason=note[:2000],
                reversible=True, reverts_event_id=None, created_at=self._clock(),
                created_by=principal.user_id,
            )  # fmt: skip
            uow.graph.add_merge_event(event)
            uow.activity.record(
                actor=principal,
                action="entity.merged",
                object_type="entity",
                object_id=source.id,
                workspace_id=workspace_id,
                before={"status": source.status.value},
                after={"merge_event_id": str(event.id), "target_entity_id": str(target.id),
                       "reason": note, "papers": sorted(str(p) for p in papers)},
            )  # fmt: skip
            return event

    def revert_merge(
        self, principal: Principal, workspace_id: UUID, event_id: UUID, *, reason: str
    ) -> EntityMergeEvent:
        """Undo a merge: the source becomes active again and readers stop redirecting it."""
        note = reason.strip()
        if not note:
            raise InvalidInputError("undoing a merge needs a reason")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            merge = uow.graph.get_merge_event(workspace_id, event_id)
            if merge is None or merge.reverts_event_id is not None:
                raise NotFoundError("entity merge", event_id)
            if not merge.reversible:
                raise InvalidTransitionError("this merge was recorded as not reversible")
            history = uow.graph.merge_events(workspace_id, merge.source_entity_id)
            if any(e.reverts_event_id == merge.id for e in history):
                raise InvalidTransitionError("this merge was already undone")
            source = uow.extraction.get_entities([merge.source_entity_id]).get(
                merge.source_entity_id
            )
            if (
                source is None
                or source.status is not EntityStatus.MERGED
                or source.merged_into_id != merge.target_entity_id
            ):
                raise InvalidTransitionError(
                    "the entity is no longer merged as this event recorded; undo later merges first"
                )
            papers = uow.graph.papers_touching(
                workspace_id, [merge.source_entity_id, merge.target_entity_id]
            )
            if uow.graph.set_entity_status(source, EntityStatus.ACTIVE, None) is None:
                raise ConflictError(_STALE)
            event = EntityMergeEvent(
                id=new_id(), tenant_id=principal.tenant_id, workspace_id=workspace_id,
                source_entity_id=merge.source_entity_id, target_entity_id=merge.target_entity_id,
                reason=note[:2000], reversible=False, reverts_event_id=merge.id,
                created_at=self._clock(), created_by=principal.user_id,
            )  # fmt: skip
            uow.graph.add_merge_event(event)
            uow.activity.record(
                actor=principal,
                action="entity.merge_reverted",
                object_type="entity",
                object_id=merge.source_entity_id,
                workspace_id=workspace_id,
                before={"status": EntityStatus.MERGED.value,
                        "merged_into_id": str(merge.target_entity_id)},
                after={"merge_event_id": str(merge.id), "revert_event_id": str(event.id),
                       "reason": note, "papers": sorted(str(p) for p in papers)},
            )  # fmt: skip
            return event

    def entity_history(
        self, principal: Principal, workspace_id: UUID, entity_id: UUID
    ) -> EntityHistory:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            entity = uow.extraction.get_entities([entity_id]).get(entity_id)
            if entity is None or entity.workspace_id != workspace_id:
                raise NotFoundError("entity", entity_id)
            return EntityHistory(
                entity,
                uow.graph.aliases_of([entity_id]).get(entity_id, []),
                uow.graph.merge_events(workspace_id, entity_id),
            )


# --------------------------------------------------------------------- traversal
def _check_predicates(predicates: Collection[str]) -> None:
    known = {p.value for p in Predicate} | {p.value for p in StructuralPredicate}
    unknown = sorted(set(predicates) - known)
    if unknown:
        raise InvalidInputError(f"unknown predicate: {', '.join(unknown)}")


def expand(
    uow: UnitOfWork,
    projection: ProjectionVersion,
    start: Sequence[GraphNode],
    scope: GraphFilter,
    limits: TraversalLimits,
) -> Subgraph:
    """Breadth-first neighbourhood, one indexed query per level, within the limits."""
    nodes: dict[UUID, GraphNode] = {node.id: node for node in start}
    depth: dict[UUID, int] = {node.id: 0 for node in start}
    edges: dict[UUID, GraphEdge] = {}
    frontier = [node.id for node in start]
    truncated = False
    for level in range(1, limits.depth + 1):
        budget = limits.max_edges - len(edges)
        if not frontier or budget <= 0:
            truncated = truncated or bool(frontier)
            break
        found = uow.graph.edges_at(projection.id, frontier, scope, limit=budget + 1)
        if len(found) > budget:
            truncated, found = True, found[:budget]
        unknown = {
            end
            for edge in found
            for end in (edge.source_node_id, edge.target_node_id)
            if end not in nodes
        }
        loaded = {
            key: node
            for key, node in uow.graph.get_nodes(projection.id, unknown).items()
            if scope.allows_node(node)
        }
        frontier = []
        for key in sorted(loaded, key=lambda k: (loaded[k].node_type.value, loaded[k].label, k)):
            if len(nodes) >= limits.max_nodes:
                truncated = True
                break
            nodes[key] = loaded[key]
            depth[key] = level
            frontier.append(key)
        for edge in found:
            if edge.source_node_id in nodes and edge.target_node_id in nodes:
                edges[edge.id] = edge
    return Subgraph(list(nodes.values()), list(edges.values()), truncated, depth)


def shortest_paths(
    uow: UnitOfWork,
    projection: ProjectionVersion,
    source: GraphNode,
    target: GraphNode,
    scope: GraphFilter,
    max_depth: int,
    limit: int,
) -> PathResult:
    if source.id == target.id:
        return PathResult([GraphPath([source], [])], False)
    parents: dict[UUID, list[tuple[UUID, GraphEdge]]] = {source.id: []}
    nodes: dict[UUID, GraphNode] = {source.id: source}
    frontier = [source.id]
    truncated = False
    budget = PATH_EDGE_BUDGET
    for _ in range(max_depth):
        if not frontier or target.id in parents:
            break
        found = uow.graph.edges_at(projection.id, frontier, scope, limit=budget + 1)
        if len(found) > budget:
            truncated, found = True, found[:budget]
        budget -= len(found)
        level: dict[UUID, list[tuple[UUID, GraphEdge]]] = defaultdict(list)
        current = set(frontier)
        for edge in found:
            for here, there in (
                (edge.source_node_id, edge.target_node_id),
                (edge.target_node_id, edge.source_node_id),
            ):
                if here in current and there not in parents:
                    level[there].append((here, edge))
        loaded = uow.graph.get_nodes(projection.id, set(level) - set(nodes))
        nodes.update({k: v for k, v in loaded.items() if scope.allows_node(v)})
        frontier = []
        for there, via in level.items():
            if there in nodes:
                parents[there] = via
                frontier.append(there)
        if budget <= 0:
            truncated = True
            break
    if target.id not in parents:
        return PathResult([], truncated)

    paths: list[GraphPath] = []

    def walk(node: UUID, tail_nodes: list[GraphNode], tail_edges: list[GraphEdge]) -> None:
        if len(paths) >= limit:
            return
        if node == source.id:
            paths.append(GraphPath([source, *tail_nodes], tail_edges))
            return
        for parent, edge in sorted(parents[node], key=lambda item: str(item[1].id)):
            walk(parent, [nodes[node], *tail_nodes], [edge, *tail_edges])

    walk(target.id, [], [])
    return PathResult(paths, truncated)


def _citation_walk(
    uow: UnitOfWork,
    projection: ProjectionVersion,
    start: GraphNode,
    scope: GraphFilter,
    direction: CitationDirection,
    limits: TraversalLimits,
) -> Subgraph:
    """Paper-to-paper citation hops. A CITES edge leaves the citing paper's version node, so
    each hop returns the version too; its ``paper_id`` names the paper it belongs to."""
    nodes: dict[UUID, GraphNode] = {start.id: start}
    depth: dict[UUID, int] = {start.id: 0}
    edges: dict[UUID, GraphEdge] = {}
    frontier = [start.id]
    truncated = False
    papers = 1
    for level in range(1, limits.depth + 1):
        if not frontier:
            break
        hop = _citation_hop(uow, projection, frontier, scope, direction, limits.max_edges)
        versions = uow.graph.get_nodes(projection.id, {e.source_node_id for e in hop} - set(nodes))
        versions.update({k: v for k, v in nodes.items() if k in {e.source_node_id for e in hop}})
        pairs: list[tuple[GraphEdge, GraphNode, UUID]] = []
        for edge in hop:
            version = versions.get(edge.source_node_id)
            if version is None or version.paper_id is None:
                continue
            citing = node_id(projection.id, RefType.PAPER, version.paper_id)
            other = edge.target_node_id if direction is CitationDirection.CITES else citing
            pairs.append((edge, version, other))
        loaded = uow.graph.get_nodes(projection.id, {other for _, _, other in pairs} - set(nodes))
        reached: list[UUID] = []
        for edge, version, other in sorted(pairs, key=lambda item: str(item[0].id)):
            node = nodes.get(other) or loaded.get(other)
            if node is None or not scope.allows_node(node):
                continue
            if other not in nodes:
                if papers >= limits.max_nodes:
                    truncated = True
                    continue
                nodes[other], depth[other] = node, level
                papers += 1
                reached.append(other)
            nodes.setdefault(version.id, version)
            depth.setdefault(version.id, level if version.paper_id != start.canonical_id else 0)
            edges[edge.id] = edge
        frontier = reached
    return Subgraph(list(nodes.values()), list(edges.values()), truncated, depth)


def _citation_hop(
    uow: UnitOfWork,
    projection: ProjectionVersion,
    papers: Sequence[UUID],
    scope: GraphFilter,
    direction: CitationDirection,
    limit: int,
) -> list[GraphEdge]:
    cites = GraphFilter(scope.paper_ids, frozenset({Predicate.CITES.value}))
    if direction is CitationDirection.CITED_BY:
        return [
            edge
            for edge in uow.graph.edges_at(projection.id, papers, cites, limit)
            if edge.target_node_id in set(papers)
        ]
    has_version = GraphFilter(scope.paper_ids, frozenset({StructuralPredicate.HAS_VERSION.value}))
    versions = [
        edge.target_node_id
        for edge in uow.graph.edges_at(projection.id, papers, has_version, limit)
        if edge.source_node_id in set(papers)
    ]
    return [
        edge
        for edge in uow.graph.edges_at(projection.id, versions, cites, limit)
        if edge.source_node_id in set(versions)
    ]


# ---------------------------------------------------------------------- entities
def _acronym(name: str) -> str:
    words = [w for w in name.replace("-", " ").split() if w[:1].isalpha()]
    return "".join(w[0] for w in words).lower() if len(words) >= 2 else ""


def find_merge_candidates(named: Sequence[tuple[Entity, list[str]]]) -> list[MergeCandidate]:
    """Pairs of entities of one type whose names suggest they are the same thing."""
    found: dict[tuple[UUID, UUID], MergeCandidate] = {}

    def add(first: Entity, second: Entity, reason: str) -> None:
        a, b = sorted((first, second), key=lambda e: str(e.id))
        if a.id != b.id and a.entity_type is b.entity_type and (a.id, b.id) not in found:
            found[(a.id, b.id)] = MergeCandidate(a, b, reason)

    by_key: dict[tuple[EntityType, str], list[Entity]] = defaultdict(list)
    for entity, aliases in named:
        keys = {name_key(entity.canonical_name)} | {name_key(alias) for alias in aliases}
        for key in keys - {""}:
            by_key[(entity.entity_type, key)].append(entity)
    for (_, key), group in by_key.items():
        for index, first in enumerate(group):
            for second in group[index + 1 :]:
                same = name_key(first.canonical_name) == name_key(second.canonical_name)
                add(first, second, "same_name" if same else f"shared_alias:{key}")
    keyed: dict[tuple[EntityType, str], list[Entity]] = defaultdict(list)
    for entity, _ in named:
        keyed[(entity.entity_type, name_key(entity.canonical_name))].append(entity)
    for entity, _ in named:
        acronym = _acronym(entity.canonical_name)
        if len(acronym) >= 2:
            for other in keyed.get((entity.entity_type, acronym), []):
                add(entity, other, "acronym")
    return sorted(
        found.values(),
        key=lambda c: (c.entity.entity_type.value, c.reason, c.entity.canonical_name.lower()),
    )


def serialize_filter(scope: GraphFilter) -> dict[str, Any]:
    return {
        "paper_ids": sorted(str(p) for p in scope.paper_ids) if scope.paper_ids else None,
        "predicates": sorted(scope.predicates),
        "review_statuses": sorted(s.value for s in scope.review_statuses),
    }
