"""The scene read model: a bounded slice of the knowledge graph shaped to be drawn (ADR-028).

At research granularity every record of a paper (its versions, experiments, results and
claims) is anchored to the paper's node, and the edges that join the same two anchors with the
same predicate are folded into one. A view then shows papers and entities, and a result that
was measured with a metric becomes the paper's edge to that metric. At records granularity
every node is its own anchor.

A folded edge keeps the graph edges it stands for, and through them the canonical record and
the evidence of each (invariant I7): a line on the screen always resolves to evidence.
"""

from collections import defaultdict, deque
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID, uuid5

from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.graph.models import GraphEdge, GraphFilter, GraphNode
from app.domain.vocabulary import RefType, RetractionStatus, ReviewStatus

DEFAULT_SCENE_NODES = 2000
MAX_SCENE_NODES = 5000
MAX_FOCUS_DEPTH = 3
# The graph edges a folded edge names; its weight says how many there are.
MAX_EDGE_SAMPLE = 50
# Identifiers of folded edges: the same two nodes and predicate give the same identifier.
SCENE_EDGE_NAMESPACE = UUID("6f1d3c2a-8b47-4e59-9a0c-5d2e7b1f4a63")

_ANCHORS = frozenset({RefType.PAPER, RefType.ENTITY})


class SceneGranularity(StrEnum):
    RESEARCH = "research"
    RECORDS = "records"


@dataclass(frozen=True, slots=True)
class SceneOptions:
    granularity: SceneGranularity = SceneGranularity.RESEARCH
    include_rejected: bool = False
    limit: int = DEFAULT_SCENE_NODES
    # When set, only nodes within ``depth`` hops of this node's anchor are kept.
    focus_node_id: UUID | None = None
    depth: int = 2

    def __post_init__(self) -> None:
        if not 1 <= self.limit <= MAX_SCENE_NODES:
            raise InvalidInputError(f"limit must be 1..{MAX_SCENE_NODES}")
        if not 1 <= self.depth <= MAX_FOCUS_DEPTH:
            raise InvalidInputError(f"depth must be 1..{MAX_FOCUS_DEPTH}")


@dataclass(frozen=True, slots=True)
class SceneNode:
    node: GraphNode
    kind: str
    # Publication year of a paper; None for anything else.
    year: int | None
    # A paper's year; for a record, its paper's; for an entity, the earliest connected paper's.
    first_year: int | None
    venue: str | None
    retracted: bool
    # Folded edges at the node in the whole slice, before any focus or truncation.
    degree: int


@dataclass(frozen=True, slots=True)
class SceneEdge:
    id: UUID
    source: UUID
    target: UUID
    predicate: str
    structural: bool
    weight: int
    evidence_count: int
    # Statements only: how many of the folded edges have each review status.
    review_statuses: Mapping[str, int]
    graph_edge_ids: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class Scene:
    nodes: list[SceneNode]
    edges: list[SceneEdge]
    truncated: bool
    # Nodes and edges of the slice before truncation.
    total_nodes: int
    total_edges: int
    # The anchor of the requested focus node, when one was asked for.
    focus_node_id: UUID | None


def scene_edge_id(source: UUID, target: UUID, predicate: str) -> UUID:
    return uuid5(SCENE_EDGE_NAMESPACE, f"{source}:{target}:{predicate}")


def edge_spans(edge: GraphEdge) -> tuple[UUID, ...]:
    """The evidence spans of a graph edge: those it names, then a citation's reference entry."""
    spans = list(edge.evidence_span_ids)
    entry = edge.qualifiers.get("entry_span_id") if edge.citation_id is not None else None
    if entry:
        entry_id = UUID(str(entry))
        if entry_id not in spans:
            spans.append(entry_id)
    return tuple(spans)


def node_kind(node: GraphNode) -> str:
    """paper, the entity type of an entity, or the record type of anything else."""
    if node.node_type is RefType.ENTITY:
        entity_type = node.properties.get("entity_type")
        return str(entity_type) if entity_type else RefType.ENTITY.value
    return node.node_type.value


def _paper_year(node: GraphNode) -> int | None:
    year = node.properties.get("year")
    return year if isinstance(year, int) and not isinstance(year, bool) else None


@dataclass
class _Fold:
    source: UUID
    target: UUID
    predicate: str
    structural: bool
    edges: list[GraphEdge]


class _Slice:
    """The scoped graph after anchoring and folding, before focus and truncation."""

    def __init__(
        self,
        nodes: Sequence[GraphNode],
        edges: Iterable[GraphEdge],
        options: SceneOptions,
        scope: GraphFilter,
    ) -> None:
        self.options = options
        allowed = {node.id: node for node in nodes if scope.allows_node(node)}
        self.papers = {
            node.canonical_id: node for node in allowed.values() if node.node_type is RefType.PAPER
        }
        self.anchor: dict[UUID, UUID] = {}
        for node in allowed.values():
            target = self._anchor_of(node)
            if target is not None:
                self.anchor[node.id] = target
        self.nodes = {
            node_id: allowed[node_id] for node_id in set(self.anchor.values()) if node_id in allowed
        }
        folds: dict[tuple[UUID, UUID, str], _Fold] = {}
        for edge in edges:
            if not scope.allows_edge(edge):
                continue
            if not options.include_rejected and edge.review_status is ReviewStatus.REJECTED:
                continue
            source = self.anchor.get(edge.source_node_id)
            target = self.anchor.get(edge.target_node_id)
            if source is None or target is None or source == target:
                continue
            key = (source, target, edge.predicate.value)
            fold = folds.get(key)
            if fold is None:
                fold = folds[key] = _Fold(source, target, key[2], edge.is_structural, [])
            fold.edges.append(edge)
        self.folds = folds
        self.adjacent: dict[UUID, set[UUID]] = defaultdict(set)
        self.degree: dict[UUID, int] = defaultdict(int)
        for fold in folds.values():
            self.adjacent[fold.source].add(fold.target)
            self.adjacent[fold.target].add(fold.source)
            self.degree[fold.source] += 1
            self.degree[fold.target] += 1
        # An entity exists through what mentions it: one with no edge left is not shown.
        for node_id in [
            node_id
            for node_id, node in self.nodes.items()
            if node.node_type is RefType.ENTITY and not self.degree.get(node_id)
        ]:
            del self.nodes[node_id]

    def _anchor_of(self, node: GraphNode) -> UUID | None:
        if self.options.granularity is SceneGranularity.RECORDS or node.node_type in _ANCHORS:
            return node.id
        paper = self.papers.get(node.paper_id) if node.paper_id else None
        return paper.id if paper is not None else None

    def own_year(self, node: GraphNode) -> int | None:
        paper = self.papers.get(node.paper_id) if node.paper_id else None
        return _paper_year(paper) if paper is not None else None

    def first_year(self, node: GraphNode) -> int | None:
        if node.paper_id is not None:
            return self.own_year(node)
        years = [
            year
            for other in self.adjacent.get(node.id, ())
            if other in self.nodes and (year := self.own_year(self.nodes[other])) is not None
        ]
        return min(years) if years else None

    def focus(self, focus_id: UUID, all_nodes: Mapping[UUID, GraphNode]) -> UUID:
        node = all_nodes.get(focus_id)
        anchor = self.anchor.get(focus_id) if node is not None else None
        if anchor is None:
            raise NotFoundError("graph node", focus_id)
        if anchor not in self.nodes:
            # An entity with no edge in the slice is still where the caller asked to start.
            self.nodes[anchor] = all_nodes[anchor]
        return anchor

    def reach(self, start: UUID, depth: int) -> set[UUID]:
        seen = {start}
        frontier: deque[tuple[UUID, int]] = deque([(start, 0)])
        while frontier:
            current, hops = frontier.popleft()
            if hops == depth:
                continue
            for other in self.adjacent.get(current, ()):
                if other not in seen and other in self.nodes:
                    seen.add(other)
                    frontier.append((other, hops + 1))
        return seen


def _scene_node(found: _Slice, node: GraphNode) -> SceneNode:
    is_paper = node.node_type is RefType.PAPER
    venue = node.properties.get("venue") if is_paper else None
    return SceneNode(
        node=node,
        kind=node_kind(node),
        year=_paper_year(node) if is_paper else None,
        first_year=found.first_year(node),
        venue=str(venue) if venue else None,
        retracted=is_paper
        and node.properties.get("retraction_status") == RetractionStatus.RETRACTED.value,
        degree=found.degree.get(node.id, 0),
    )


def _scene_edge(fold: _Fold) -> SceneEdge:
    spans = {span for edge in fold.edges for span in edge_spans(edge)}
    statuses: dict[str, int] = defaultdict(int)
    if not fold.structural:
        for edge in fold.edges:
            if edge.review_status is not None:
                statuses[edge.review_status.value] += 1
    ordered = sorted(edge.id for edge in fold.edges)
    return SceneEdge(
        id=scene_edge_id(fold.source, fold.target, fold.predicate),
        source=fold.source,
        target=fold.target,
        predicate=fold.predicate,
        structural=fold.structural,
        weight=len(fold.edges),
        evidence_count=len(spans),
        review_statuses=dict(sorted(statuses.items())),
        graph_edge_ids=tuple(ordered[:MAX_EDGE_SAMPLE]),
    )


def build_scene(
    nodes: Sequence[GraphNode],
    edges: Iterable[GraphEdge],
    options: SceneOptions,
    scope: GraphFilter | None = None,
) -> Scene:
    """Anchor, fold, focus and bound one build of the graph for drawing."""
    found = _Slice(nodes, edges, options, scope or GraphFilter())
    focus: UUID | None = None
    kept = set(found.nodes)
    if options.focus_node_id is not None:
        focus = found.focus(options.focus_node_id, {node.id: node for node in nodes})
        kept = found.reach(focus, options.depth)
    folds = [f for f in found.folds.values() if f.source in kept and f.target in kept]
    total_nodes, total_edges = len(kept), len(folds)

    def rank(node_id: UUID) -> tuple[int, int, int, str, str]:
        node = found.nodes[node_id]
        return (
            0 if node_id == focus else 1,
            -found.degree.get(node_id, 0),
            0 if node.node_type is RefType.PAPER else 1,
            node.label,
            str(node_id),
        )

    ordered = sorted(kept, key=rank)
    truncated = len(ordered) > options.limit
    if truncated:
        ordered = ordered[: options.limit]
        survivors = set(ordered)
        folds = [f for f in folds if f.source in survivors and f.target in survivors]
    folds.sort(key=lambda f: (str(f.source), str(f.target), f.predicate))
    return Scene(
        nodes=[_scene_node(found, found.nodes[node_id]) for node_id in ordered],
        edges=[_scene_edge(fold) for fold in folds],
        truncated=truncated,
        total_nodes=total_nodes,
        total_edges=total_edges,
        focus_node_id=focus,
    )
