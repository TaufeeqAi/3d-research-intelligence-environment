"""From the graph projection to the graph that communities are found in (``graphrag-adapter-1``).

The projection has a node for every paper, version, experiment, result and entity. Communities
are groups of papers and entities, so each version, experiment and result node stands for the
paper it belongs to, and the edges inside one paper (a paper has a version, a version has an
experiment) disappear. What remains is a weighted, undirected graph:

* a relationship between a paper and an entity, or between two entities, counts by how much
  it says (proposing a method ties more than mentioning it), and only if the review policy
  admits its review status;
* a citation between two papers of the workspace counts once per reference entry;
* an entity mention is a weak tie, and a result's subject a strong one.

Every link keeps the relationships, citations and evidence spans it was built from, so that a
community can lead back to the places in the papers that justify it.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from uuid import UUID

from app.domain.graph.models import GraphEdge, GraphNode
from app.domain.graphrag.models import IndexConfiguration, NodeKey, NodeType, ReviewPolicy
from app.domain.vocabulary import Predicate, RefType, ReviewStatus, StructuralPredicate

MAX_LINK_SPANS = 12

# How strongly one edge ties its two ends together.
WEIGHTS: Mapping[str, float] = {
    Predicate.PROPOSES.value: 3.0,
    Predicate.INTRODUCES_DATASET.value: 3.0,
    Predicate.INTRODUCES_METRIC.value: 3.0,
    Predicate.USES_DATASET.value: 2.0,
    Predicate.MEASURED_WITH.value: 2.0,
    Predicate.EVALUATES_ON_TASK.value: 2.0,
    Predicate.COMPARES_AGAINST.value: 2.0,
    Predicate.EXTENDS.value: 2.0,
    Predicate.VARIANT_OF.value: 2.0,
    Predicate.AUTHORED_BY.value: 1.0,
    Predicate.AFFILIATED_WITH.value: 1.0,
    Predicate.REPORTS.value: 1.0,
    Predicate.RELATED_TO.value: 1.0,
    Predicate.CITES.value: 1.0,
    StructuralPredicate.RESULT_FOR.value: 2.0,
    StructuralPredicate.MENTIONS.value: 0.5,
}
# Structural edges inside one paper; they say nothing about how papers relate.
_INSIDE_A_PAPER = frozenset(
    {
        StructuralPredicate.HAS_VERSION.value,
        StructuralPredicate.HAS_EXPERIMENT.value,
        StructuralPredicate.HAS_RESULT.value,
    }
)
_NEVER = frozenset({ReviewStatus.REJECTED, ReviewStatus.DISPUTED})


@dataclass(frozen=True, slots=True)
class CorpusNode:
    key: NodeKey
    label: str
    entity_type: str | None = None


@dataclass(slots=True)
class CorpusLink:
    """All the edges between two nodes, merged: their weight, records and evidence."""

    a: NodeKey
    b: NodeKey
    weight: float = 0.0
    predicates: set[str] = field(default_factory=set)
    relationship_ids: set[UUID] = field(default_factory=set)
    citation_ids: set[UUID] = field(default_factory=set)
    evidence_span_ids: list[UUID] = field(default_factory=list)
    paper_ids: set[UUID] = field(default_factory=set)

    @property
    def ends(self) -> tuple[NodeKey, NodeKey]:
        return (self.a, self.b)

    def other(self, key: NodeKey) -> NodeKey:
        return self.b if key == self.a else self.a

    def add(self, edge: GraphEdge, weight: float) -> None:
        self.weight += weight
        self.predicates.add(edge.predicate.value)
        if edge.relationship_id is not None:
            self.relationship_ids.add(edge.relationship_id)
        if edge.citation_id is not None:
            self.citation_ids.add(edge.citation_id)
        if edge.paper_id is not None:
            self.paper_ids.add(edge.paper_id)
        for span in edge.evidence_span_ids:
            if len(self.evidence_span_ids) >= MAX_LINK_SPANS:
                break
            if span not in self.evidence_span_ids:
                self.evidence_span_ids.append(span)


@dataclass(frozen=True, slots=True)
class CorpusGraph:
    nodes: Mapping[NodeKey, CorpusNode]
    links: Mapping[tuple[NodeKey, NodeKey], CorpusLink]

    def weights(self) -> dict[tuple[NodeKey, NodeKey], float]:
        return {ends: link.weight for ends, link in self.links.items()}

    def fingerprint(self) -> str:
        """A hash of what the graph says, independent of row identifiers and of the
        projection version it was read from."""
        node_rows = sorted(
            [str(key), node.label, node.entity_type or ""] for key, node in self.nodes.items()
        )
        link_rows = sorted(
            [
                str(link.a),
                str(link.b),
                f"{link.weight:.6f}",
                sorted(link.predicates),
                sorted(str(value) for value in link.relationship_ids),
                sorted(str(value) for value in link.citation_ids),
                sorted(str(value) for value in link.evidence_span_ids),
            ]
            for link in self.links.values()
        )
        payload = json.dumps({"nodes": node_rows, "links": link_rows}, separators=(",", ":"))
        return hashlib.sha256(payload.encode()).hexdigest()


def _key(node: GraphNode) -> NodeKey | None:
    if node.node_type is RefType.PAPER:
        return NodeKey(NodeType.PAPER, node.canonical_id)
    if node.node_type is RefType.ENTITY:
        return NodeKey(NodeType.ENTITY, node.canonical_id)
    if node.paper_id is not None:
        return NodeKey(NodeType.PAPER, node.paper_id)
    return None


def admits(edge: GraphEdge, configuration: IndexConfiguration) -> bool:
    """Whether the edge counts under the configuration's review policy."""
    predicate = edge.predicate.value
    if predicate in _INSIDE_A_PAPER or predicate not in WEIGHTS:
        return False
    if edge.is_structural:
        return predicate != StructuralPredicate.MENTIONS.value or configuration.include_mentions
    if predicate == Predicate.CITES.value:
        return configuration.include_citations
    status = edge.review_status
    if status is None or status in _NEVER:
        return False
    return configuration.review_policy is ReviewPolicy.NOT_REJECTED or status.is_accepted


def corpus_graph(
    nodes: Sequence[GraphNode], edges: Sequence[GraphEdge], configuration: IndexConfiguration
) -> CorpusGraph:
    keys: dict[UUID, NodeKey] = {}
    graph_nodes: dict[NodeKey, CorpusNode] = {}
    for node in nodes:
        key = _key(node)
        if key is None:
            continue
        keys[node.id] = key
        if node.node_type in (RefType.PAPER, RefType.ENTITY):
            entity_type = node.properties.get("entity_type")
            graph_nodes[key] = CorpusNode(
                key, node.label, str(entity_type) if entity_type else None
            )
    links: dict[tuple[NodeKey, NodeKey], CorpusLink] = {}
    for edge in sorted(edges, key=lambda e: str(e.id)):
        if not admits(edge, configuration):
            continue
        source, target = keys.get(edge.source_node_id), keys.get(edge.target_node_id)
        if source is None or target is None or source == target:
            continue
        if source not in graph_nodes or target not in graph_nodes:
            continue
        a, b = sorted((source, target))
        link = links.get((a, b))
        if link is None:
            link = links[(a, b)] = CorpusLink(a, b)
        link.add(edge, WEIGHTS[edge.predicate.value])
    return CorpusGraph(graph_nodes, links)
