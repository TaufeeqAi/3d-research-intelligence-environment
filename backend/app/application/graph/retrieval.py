"""Graph retrieval: evidence reached through the knowledge graph (configuration D).

A question that names papers or entities is answered partly by structure. "Which papers build
on WorldSim?" is about citations, and the sentences that cite WorldSim may say "[3]" and never
its name, so text search cannot find them; the citation graph can. "Which papers use
Kinetics-600?" asks for every paper connected to one entity, which a top-k text ranking may cut
short.

The route returns evidence spans in rank order. The retrieval service maps them to chunks and
fuses that list with the hybrid ranking, so the answer is still built from passages of the
papers, never from graph labels. A question that names nothing in the graph gets no leads, and
its retrieval is unchanged.
"""

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.application.ports import UnitOfWork
from app.domain.graph.linking import (
    LINKER_VERSION,
    PREDICATE_WEIGHTS,
    Anchor,
    CitationDirection,
    citation_direction,
    find_names,
)
from app.domain.graph.models import GraphEdge, GraphFilter, final_entity, node_id
from app.domain.research.planning import PaperRef, short_name
from app.domain.vocabulary import Predicate, RefType, StructuralPredicate

MAX_ANCHORS = 6
MAX_EDGES_PER_ANCHOR = 500
_ENTITY_PREDICATES = frozenset(PREDICATE_WEIGHTS)


@dataclass(frozen=True, slots=True)
class GraphLeads:
    anchors: tuple[Anchor, ...] = ()
    # Evidence spans in rank order, with the paper each belongs to.
    spans: tuple[tuple[UUID, UUID], ...] = ()
    papers: tuple[UUID, ...] = ()
    notes: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "linker": LINKER_VERSION,
            "anchors": [
                {"type": a.node_type, "id": str(a.canonical_id), "name": a.name}
                for a in self.anchors
            ],
            "papers": [str(p) for p in self.papers],
            "spans": len(self.spans),
            **self.notes,
        }


def find_leads(
    uow: UnitOfWork,
    workspace_id: UUID,
    papers: Sequence[PaperRef],
    allowed: frozenset[UUID],
    question: str,
) -> GraphLeads:
    projection = uow.graph.projection(workspace_id)
    if projection is None or not allowed:
        return GraphLeads(notes={"skipped": "no_graph" if projection is None else "no_papers"})
    paper_names = {
        paper.paper_id: [name for name in (paper.title, short_name(paper.title), *paper.identifiers)
                         if name]
        for paper in papers
        if paper.paper_id in allowed
    }  # fmt: skip
    anchors = find_names(question, paper_names, RefType.PAPER.value)
    entity_names = {
        entity.id: [entity.canonical_name, *aliases]
        for entity, aliases in uow.graph.entity_names(workspace_id)
    }
    taken = {a.position for a in anchors}
    anchors += [
        anchor
        for anchor in find_names(question, entity_names, RefType.ENTITY.value)
        if anchor.position not in taken
    ]
    anchors = sorted(anchors, key=lambda a: a.position)[:MAX_ANCHORS]
    if not anchors:
        return GraphLeads()

    scope = GraphFilter(allowed)
    merged = uow.graph.merged_entities(workspace_id)
    # paper -> anchors it connects to, total weight, and evidence spans with their weight
    connected: dict[UUID, set[int]] = defaultdict(set)
    weight: dict[UUID, int] = defaultdict(int)
    evidence: dict[UUID, list[tuple[int, UUID]]] = defaultdict(list)
    used: list[Anchor] = []

    def collect(index: int, paper_id: UUID | None, edge: GraphEdge, value: int) -> None:
        if paper_id is None or paper_id not in allowed:
            return
        connected[paper_id].add(index)
        weight[paper_id] += value
        evidence[paper_id].extend((value, span) for span in edge.evidence_span_ids)

    for index, anchor in enumerate(anchors):
        if anchor.node_type == RefType.PAPER.value:
            direction = citation_direction(question, anchor)
            if direction is None:
                continue  # a named paper without a citation question is left to text search
            edges = _citation_edges(uow, projection.id, anchor.canonical_id, scope, direction)
            for edge in edges:
                collect(index, edge.paper_id, edge, 3)
        else:
            entity = final_entity(anchor.canonical_id, merged)
            node = node_id(projection.id, RefType.ENTITY, entity)
            for edge in uow.graph.edges_at(
                projection.id,
                [node],
                GraphFilter(allowed, _ENTITY_PREDICATES),
                MAX_EDGES_PER_ANCHOR,
            ):
                collect(index, edge.paper_id, edge, PREDICATE_WEIGHTS.get(edge.predicate.value, 1))
        used.append(anchor)

    ranked = sorted(connected, key=lambda p: (-len(connected[p]), -weight[p], str(p)))
    spans: list[tuple[UUID, UUID]] = []
    seen: set[UUID] = set()
    for paper_id in ranked:
        for _, span in sorted(evidence[paper_id], key=lambda item: -item[0]):
            if span not in seen:
                seen.add(span)
                spans.append((span, paper_id))
    return GraphLeads(tuple(used), tuple(spans), tuple(ranked))


def _citation_edges(
    uow: UnitOfWork,
    projection_version_id: UUID,
    paper_id: UUID,
    scope: GraphFilter,
    direction: CitationDirection,
) -> list[GraphEdge]:
    cites = GraphFilter(scope.paper_ids, frozenset({Predicate.CITES.value}))
    paper = node_id(projection_version_id, RefType.PAPER, paper_id)
    if direction is CitationDirection.CITING:
        return [
            edge
            for edge in uow.graph.edges_at(
                projection_version_id, [paper], cites, MAX_EDGES_PER_ANCHOR
            )
            if edge.target_node_id == paper
        ]
    has_version = GraphFilter(scope.paper_ids, frozenset({StructuralPredicate.HAS_VERSION.value}))
    versions = [
        edge.target_node_id
        for edge in uow.graph.edges_at(projection_version_id, [paper], has_version, 50)
        if edge.source_node_id == paper
    ]
    return [
        edge
        for edge in uow.graph.edges_at(projection_version_id, versions, cites, MAX_EDGES_PER_ANCHOR)
        if edge.source_node_id in set(versions)
    ]
