"""The knowledge graph: canonical relationships and citations, and their derived projection.

Relationships and citations are canonical records (ontology §3.7). The graph projection
(``kg_nodes``, ``kg_edges``) is derived from them and from the foreign keys of the canonical
records; it can be dropped and rebuilt (invariant I7, ADR-008).
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID, uuid5

from app.domain.common.errors import InvalidInputError
from app.domain.common.ids import new_id
from app.domain.vocabulary import (
    EntityType,
    GraphRecordType,
    Origin,
    Predicate,
    RefType,
    RelationshipBasis,
    ReviewableType,
    ReviewDecision,
    ReviewStatus,
    StructuralPredicate,
)

GRAPH_PROJECTION = "knowledge_graph"
# Changing what the projection contains requires a new version: a rebuild then produces it.
PROJECTOR_VERSION = "graph-1"
# The audit action, and outbox event, of deriving one paper version's relationships.
RELATED_ACTION = "paper_version.related"

type GraphPredicate = Predicate | StructuralPredicate

_NAMESPACE = UUID("6f1c2b0e-5d1a-4f7e-9a53-1c2d3e4f5a6b")


def graph_predicate(value: str) -> GraphPredicate:
    try:
        return Predicate(value)
    except ValueError:
        return StructuralPredicate(value)


# ----------------------------------------------------------------- canonical records
@dataclass(frozen=True, slots=True)
class Relationship:
    """A typed relation between two scientific objects (ontology §3.7)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    subject_type: RefType
    subject_id: UUID
    predicate: Predicate
    object_type: RefType
    object_id: UUID
    qualifiers: Mapping[str, Any]
    basis: RelationshipBasis
    inference_rule: str | None
    inference_inputs: Mapping[str, Any] | None
    reviewer_id: UUID | None
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    superseded_by_id: UUID | None
    paper_version_id: UUID | None
    derivation: str | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class Citation:
    """One entry of a paper version's reference list (table ``paper_citations``)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    citing_paper_version_id: UUID
    ordinal: int | None
    raw_reference_text: str
    parsed_reference: Mapping[str, Any] | None
    resolved_paper_id: UUID | None
    reference_entry_span_id: UUID | None
    label: str | None
    resolution: Mapping[str, Any] | None
    derivation: str | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class CitationMention:
    """A place in the text that cites a reference entry."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    citation_id: UUID
    evidence_span_id: UUID
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class EntityMergeEvent:
    """A merge of one entity into another, or the undoing of one (``reverts_event_id``)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    source_entity_id: UUID
    target_entity_id: UUID
    reason: str
    reversible: bool
    reverts_event_id: UUID | None
    created_at: datetime
    created_by: UUID | None


# A reviewer's decision, in the words of the generic review record.
_DECISIONS: Mapping[ReviewStatus, ReviewDecision] = {
    ReviewStatus.HUMAN_VERIFIED: ReviewDecision.APPROVED,
    ReviewStatus.REJECTED: ReviewDecision.REJECTED,
    ReviewStatus.DISPUTED: ReviewDecision.CHANGES_REQUESTED,
    ReviewStatus.PROPOSED: ReviewDecision.CHANGES_REQUESTED,
}


@dataclass(frozen=True, slots=True)
class HumanReview:
    """A person's review of a reviewable object (table ``human_reviews``)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID | None
    object_type: ReviewableType
    object_id: UUID
    reviewer_id: UUID
    decision: ReviewDecision
    rationale: str | None
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def of_transition(
        cls,
        relationship: Relationship,
        reviewer_id: UUID,
        before: ReviewStatus,
        after: ReviewStatus,
        reason: str | None,
        now: datetime,
    ) -> HumanReview:
        return cls(
            id=new_id(),
            tenant_id=relationship.tenant_id,
            workspace_id=relationship.workspace_id,
            project_id=None,
            object_type=ReviewableType.RELATIONSHIP,
            object_id=relationship.id,
            reviewer_id=reviewer_id,
            decision=_DECISIONS[after],
            rationale=f"{before.value} -> {after.value}" + (f": {reason}" if reason else ""),
            created_at=now,
            created_by=reviewer_id,
        )


@dataclass(frozen=True, slots=True)
class MentionRef:
    """An entity mention with the paper version and place of its span."""

    id: UUID
    entity_id: UUID
    evidence_span_id: UUID
    paper_version_id: UUID
    extraction_run_id: UUID | None
    surface_text: str
    char_start: int | None


@dataclass(frozen=True, slots=True)
class PaperAuthor:
    id: UUID
    paper_id: UUID
    ordinal: int
    name_text: str
    researcher_entity_id: UUID | None


def final_entity(entity_id: UUID, merged: Mapping[UUID, UUID]) -> UUID:
    """The entity an id stands for after merges.

    A merge never rewrites the records that name the merged entity; readers follow
    ``merged_into_id`` instead (ontology §3.7), so undoing the merge restores every reference.
    """
    seen: set[UUID] = set()
    while entity_id in merged and entity_id not in seen:
        seen.add(entity_id)
        entity_id = merged[entity_id]
    return entity_id


# ------------------------------------------------------------------- the projection
def node_id(projection_version_id: UUID, node_type: RefType, canonical_id: UUID) -> UUID:
    """Node identifiers are a function of what they stand for, so writing again is a no-op."""
    return uuid5(_NAMESPACE, f"node:{projection_version_id}:{node_type.value}:{canonical_id}")


def edge_id(
    projection_version_id: UUID,
    predicate: GraphPredicate,
    source: UUID,
    target: UUID,
    canonical_source: UUID,
) -> UUID:
    return uuid5(
        _NAMESPACE,
        f"edge:{projection_version_id}:{predicate.value}:{source}:{target}:{canonical_source}",
    )


@dataclass(frozen=True, slots=True)
class GraphNode:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    projection_version_id: UUID
    node_type: RefType
    canonical_id: UUID
    label: str
    paper_id: UUID | None
    properties: Mapping[str, Any] = field(default_factory=dict)

    @property
    def entity_type(self) -> EntityType | None:
        value = self.properties.get("entity_type")
        return EntityType(value) if value else None


@dataclass(frozen=True, slots=True)
class GraphEdge:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    projection_version_id: UUID
    source_node_id: UUID
    target_node_id: UUID
    predicate: GraphPredicate
    relationship_id: UUID | None
    citation_id: UUID | None
    record_type: GraphRecordType | None
    record_id: UUID | None
    basis: RelationshipBasis | None
    review_status: ReviewStatus | None
    paper_id: UUID | None
    qualifiers: Mapping[str, Any] = field(default_factory=dict)

    @property
    def canonical_source(self) -> UUID:
        source = self.relationship_id or self.citation_id or self.record_id
        if source is None:  # pragma: no cover - a database check forbids it
            raise InvalidInputError("a graph edge must name its canonical source")
        return source

    @property
    def is_structural(self) -> bool:
        return isinstance(self.predicate, StructuralPredicate)

    @property
    def evidence_span_ids(self) -> tuple[UUID, ...]:
        return tuple(UUID(value) for value in self.qualifiers.get("evidence_span_ids", ()))


def fingerprint(nodes: Sequence[GraphNode], edges: Iterable[GraphEdge]) -> str:
    """A hash of what a projection says, independent of its version and row identifiers.

    Two builds from the same canonical records have the same fingerprint; this is how a
    rebuild is shown to reproduce the projection (ADR-008 validation).
    """
    canonical = {node.id: (node.node_type.value, str(node.canonical_id)) for node in nodes}
    node_rows = sorted(
        [*canonical[node.id], node.label, json.dumps(node.properties, sort_keys=True, default=str)]
        for node in nodes
    )
    edge_rows = sorted(
        [
            edge.predicate.value,
            *canonical[edge.source_node_id],
            *canonical[edge.target_node_id],
            str(edge.canonical_source),
            edge.basis.value if edge.basis else "",
            edge.review_status.value if edge.review_status else "",
            json.dumps(edge.qualifiers, sort_keys=True, default=str),
        ]
        for edge in edges
    )
    payload = json.dumps({"nodes": node_rows, "edges": edge_rows}, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


# ------------------------------------------------------------------------ traversal
MAX_DEPTH = 3
MAX_PATH_DEPTH = 4
MAX_NODES = 500
MAX_EDGES = 2000


@dataclass(frozen=True, slots=True)
class TraversalLimits:
    """Bounds on every traversal (ADR-008): depth, nodes and edges returned."""

    depth: int = 1
    max_nodes: int = 100
    max_edges: int = 300

    def __post_init__(self) -> None:
        if not 1 <= self.depth <= MAX_DEPTH:
            raise InvalidInputError(f"depth must be between 1 and {MAX_DEPTH}")
        if not 1 <= self.max_nodes <= MAX_NODES:
            raise InvalidInputError(f"max_nodes must be between 1 and {MAX_NODES}")
        if not 1 <= self.max_edges <= MAX_EDGES:
            raise InvalidInputError(f"max_edges must be between 1 and {MAX_EDGES}")


@dataclass(frozen=True, slots=True)
class GraphFilter:
    """What a traversal may see.

    ``paper_ids`` limits it to the papers of a project; None means the whole workspace.
    ``predicates`` and ``review_statuses`` narrow the edges followed; empty means all.
    """

    paper_ids: frozenset[UUID] | None = None
    predicates: frozenset[str] = frozenset()
    review_statuses: frozenset[ReviewStatus] = frozenset()

    def allows_node(self, node: GraphNode) -> bool:
        return self.paper_ids is None or node.paper_id is None or node.paper_id in self.paper_ids

    def allows_edge(self, edge: GraphEdge) -> bool:
        if (
            self.paper_ids is not None
            and edge.paper_id is not None
            and (edge.paper_id not in self.paper_ids)
        ):
            return False
        if self.predicates and edge.predicate.value not in self.predicates:
            return False
        # A structural edge has no status; a status filter applies to statements only.
        return not (
            self.review_statuses
            and edge.review_status is not None
            and edge.review_status not in self.review_statuses
        )


@dataclass(frozen=True, slots=True)
class Subgraph:
    nodes: Sequence[GraphNode]
    edges: Sequence[GraphEdge]
    truncated: bool
    depth: Mapping[UUID, int] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class GraphPath:
    """A path from one node to another: nodes in order, and the edge between each pair."""

    nodes: Sequence[GraphNode]
    edges: Sequence[GraphEdge]

    @property
    def length(self) -> int:
        return len(self.edges)
