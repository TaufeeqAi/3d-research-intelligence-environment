"""Relationships, citations, entity merges and the graph projection in PostgreSQL (ADR-008).

Traversal is done by the application one level at a time through ``edges_at``, an indexed
lookup bounded by a limit, so no query here can walk an unbounded part of the graph.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, and_, delete, exists, func, insert, or_, select, union, update
from sqlalchemy.dialects.postgresql import insert as upsert

from app.domain.extraction.models import Entity
from app.domain.graph.models import (
    GRAPH_PROJECTION,
    RELATED_ACTION,
    Citation,
    CitationMention,
    EntityMergeEvent,
    GraphEdge,
    GraphFilter,
    GraphNode,
    HumanReview,
    MentionRef,
    PaperAuthor,
    Relationship,
    graph_predicate,
)
from app.domain.retrieval.records import ProjectionVersion
from app.domain.vocabulary import (
    EntityStatus,
    EntityType,
    ProjectionStatus,
    RefType,
    RelationshipBasis,
    ReviewStatus,
)
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.analysis import human_reviews
from app.infrastructure.postgres.tables.entities import (
    entities,
    entity_aliases,
    entity_mentions,
    entity_merge_events,
    relationship_evidence,
    relationships,
)
from app.infrastructure.postgres.tables.evidence import source_spans
from app.infrastructure.postgres.tables.experiments import experiments, results
from app.infrastructure.postgres.tables.governance import audit_events
from app.infrastructure.postgres.tables.projections import kg_edges, kg_nodes, projection_versions
from app.infrastructure.postgres.tables.publications import (
    paper_authors,
    paper_citation_mentions,
    paper_citations,
    paper_versions,
)

_BATCH = 500


def _node(row: Any) -> GraphNode:
    return to_model(GraphNode, row)


def _edge(row: Any) -> GraphEdge:
    edge = to_model(GraphEdge, row)
    return replace(edge, predicate=graph_predicate(row.predicate))


class PostgresGraphRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------ relationships
    def derived_runs(self, paper_version_id: UUID) -> set[UUID]:
        # Each derivation is recorded in the audit trail, also when its rules found nothing.
        rows = self._connection.execute(
            select(audit_events.c.after_summary["extraction_run_id"].astext).where(
                audit_events.c.action == RELATED_ACTION,
                audit_events.c.object_id == paper_version_id,
            )
        )
        return {UUID(value) for (value,) in rows if value}

    def add_relationships(self, items: Sequence[Relationship]) -> None:
        for start in range(0, len(items), _BATCH):
            self._connection.execute(
                insert(relationships),
                [to_values(item, relationships) for item in items[start : start + _BATCH]],
            )

    def get_relationship(self, workspace_id: UUID, relationship_id: UUID) -> Relationship | None:
        row = self._connection.execute(
            select(relationships).where(
                relationships.c.workspace_id == workspace_id,
                relationships.c.id == relationship_id,
            )
        ).first()
        return to_model(Relationship, row) if row else None

    def list_relationships(
        self,
        workspace_id: UUID,
        *,
        paper_version_ids: Collection[UUID] | None = None,
        ids: Collection[UUID] | None = None,
        unscoped: bool = False,
    ) -> list[Relationship]:
        statement = select(relationships).where(relationships.c.workspace_id == workspace_id)
        if paper_version_ids is not None:
            statement = statement.where(relationships.c.paper_version_id.in_(paper_version_ids))
        if ids is not None:
            statement = statement.where(relationships.c.id.in_(ids))
        if unscoped:
            statement = statement.where(relationships.c.paper_version_id.is_(None))
        rows = self._connection.execute(statement.order_by(relationships.c.id))
        return [to_model(Relationship, row) for row in rows]

    def find_relationships(
        self,
        workspace_id: UUID,
        *,
        review_status: ReviewStatus | None,
        predicate: str | None,
        limit: int,
        offset: int,
    ) -> list[Relationship]:
        statement = select(relationships).where(relationships.c.workspace_id == workspace_id)
        if review_status is not None:
            statement = statement.where(relationships.c.review_status == review_status.value)
        if predicate is not None:
            statement = statement.where(relationships.c.predicate == predicate)
        rows = self._connection.execute(
            statement.order_by(relationships.c.id.desc()).limit(limit).offset(offset)
        )
        return [to_model(Relationship, row) for row in rows]

    def update_relationship_status(
        self, relationship: Relationship, status: ReviewStatus, reviewer_id: UUID | None
    ) -> Relationship | None:
        values: dict[str, Any] = {"review_status": status.value}
        if reviewer_id is not None:
            values["reviewer_id"] = reviewer_id
        row = self._connection.execute(
            update(relationships)
            .where(
                relationships.c.id == relationship.id,
                relationships.c.row_version == relationship.row_version,
            )
            .values(**values)
            .returning(relationships)
        ).first()
        return to_model(Relationship, row) if row else None

    def add_human_review(self, review: HumanReview) -> None:
        self._connection.execute(insert(human_reviews).values(to_values(review, human_reviews)))

    # ---------------------------------------------------------------------- citations
    def add_citations(
        self, citations: Sequence[Citation], mentions: Sequence[CitationMention]
    ) -> None:
        if citations:
            self._connection.execute(
                insert(paper_citations), [to_values(c, paper_citations) for c in citations]
            )
        if mentions:
            self._connection.execute(
                upsert(paper_citation_mentions)
                .values([to_values(m, paper_citation_mentions) for m in mentions])
                .on_conflict_do_nothing(
                    constraint="uq_paper_citation_mentions_citation_id_evidence_span_id"
                )
            )

    def citations_of(self, paper_version_ids: Collection[UUID]) -> list[Citation]:
        if not paper_version_ids:
            return []
        rows = self._connection.execute(
            select(paper_citations)
            .where(
                paper_citations.c.citing_paper_version_id.in_(paper_version_ids),
                paper_citations.c.ordinal.is_not(None),
            )
            .order_by(paper_citations.c.citing_paper_version_id, paper_citations.c.ordinal)
        )
        return [to_model(Citation, row) for row in rows]

    def citation_mentions(self, citation_ids: Collection[UUID]) -> dict[UUID, list[UUID]]:
        if not citation_ids:
            return {}
        rows = self._connection.execute(
            select(
                paper_citation_mentions.c.citation_id, paper_citation_mentions.c.evidence_span_id
            )
            .join(source_spans, source_spans.c.id == paper_citation_mentions.c.evidence_span_id)
            .where(paper_citation_mentions.c.citation_id.in_(citation_ids))
            .order_by(source_spans.c.char_start, source_spans.c.id)
        )
        found: dict[UUID, list[UUID]] = {}
        for row in rows:
            found.setdefault(row.citation_id, []).append(row.evidence_span_id)
        return found

    def unresolved_citations(self, workspace_id: UUID) -> list[Citation]:
        rows = self._connection.execute(
            select(paper_citations)
            .where(
                paper_citations.c.workspace_id == workspace_id,
                paper_citations.c.resolved_paper_id.is_(None),
                paper_citations.c.ordinal.is_not(None),
            )
            .order_by(paper_citations.c.id)
        )
        return [to_model(Citation, row) for row in rows]

    def resolve_citation(
        self, citation: Citation, paper_id: UUID, resolution: Mapping[str, Any]
    ) -> bool:
        result = self._connection.execute(
            update(paper_citations)
            .where(
                paper_citations.c.id == citation.id,
                paper_citations.c.resolved_paper_id.is_(None),
            )
            .values(resolved_paper_id=paper_id, resolution=dict(resolution))
        )
        return result.rowcount == 1

    def citing_papers(self, citation_ids: Collection[UUID]) -> set[UUID]:
        if not citation_ids:
            return set()
        rows = self._connection.execute(
            select(paper_versions.c.paper_id)
            .join(paper_citations, paper_citations.c.citing_paper_version_id == paper_versions.c.id)
            .where(paper_citations.c.id.in_(citation_ids))
            .distinct()
        )
        return {row.paper_id for row in rows}

    # ----------------------------------------------------------------------- entities
    def mentions_of(self, paper_version_ids: Collection[UUID]) -> list[MentionRef]:
        if not paper_version_ids:
            return []
        rows = self._connection.execute(
            select(
                entity_mentions.c.id,
                entity_mentions.c.entity_id,
                entity_mentions.c.evidence_span_id,
                source_spans.c.paper_version_id,
                entity_mentions.c.extraction_run_id,
                entity_mentions.c.surface_text,
                source_spans.c.char_start,
            )
            .join(source_spans, source_spans.c.id == entity_mentions.c.evidence_span_id)
            .where(source_spans.c.paper_version_id.in_(paper_version_ids))
            .order_by(
                source_spans.c.paper_version_id, source_spans.c.char_start, entity_mentions.c.id
            )
        )
        return [MentionRef(**row._mapping) for row in rows]

    def aliases_of(self, entity_ids: Collection[UUID]) -> dict[UUID, list[str]]:
        if not entity_ids:
            return {}
        rows = self._connection.execute(
            select(entity_aliases.c.entity_id, entity_aliases.c.alias_text)
            .where(entity_aliases.c.entity_id.in_(entity_ids))
            .order_by(entity_aliases.c.alias_text)
        )
        found: dict[UUID, list[str]] = {}
        for row in rows:
            found.setdefault(row.entity_id, []).append(row.alias_text)
        return found

    def authors_of(self, paper_id: UUID) -> list[PaperAuthor]:
        rows = self._connection.execute(
            select(
                paper_authors.c.id,
                paper_authors.c.paper_id,
                paper_authors.c.ordinal,
                paper_authors.c.name_text,
                paper_authors.c.researcher_entity_id,
            )
            .where(paper_authors.c.paper_id == paper_id)
            .order_by(paper_authors.c.ordinal)
        )
        return [PaperAuthor(**row._mapping) for row in rows]

    def link_author(self, author_id: UUID, entity_id: UUID) -> None:
        self._connection.execute(
            update(paper_authors)
            .where(paper_authors.c.id == author_id, paper_authors.c.researcher_entity_id.is_(None))
            .values(researcher_entity_id=entity_id)
        )

    def merged_entities(self, workspace_id: UUID) -> dict[UUID, UUID]:
        rows = self._connection.execute(
            select(entities.c.id, entities.c.merged_into_id).where(
                entities.c.workspace_id == workspace_id,
                entities.c.status == EntityStatus.MERGED.value,
            )
        )
        return {row.id: row.merged_into_id for row in rows}

    def set_entity_status(
        self, entity: Entity, status: EntityStatus, merged_into_id: UUID | None
    ) -> Entity | None:
        row = self._connection.execute(
            update(entities)
            .where(entities.c.id == entity.id, entities.c.row_version == entity.row_version)
            .values(status=status.value, merged_into_id=merged_into_id)
            .returning(entities)
        ).first()
        return to_model(Entity, row) if row else None

    def add_merge_event(self, event: EntityMergeEvent) -> None:
        self._connection.execute(
            insert(entity_merge_events).values(to_values(event, entity_merge_events))
        )

    def get_merge_event(self, workspace_id: UUID, event_id: UUID) -> EntityMergeEvent | None:
        row = self._connection.execute(
            select(entity_merge_events).where(
                entity_merge_events.c.workspace_id == workspace_id,
                entity_merge_events.c.id == event_id,
            )
        ).first()
        return to_model(EntityMergeEvent, row) if row else None

    def merge_events(self, workspace_id: UUID, entity_id: UUID) -> list[EntityMergeEvent]:
        rows = self._connection.execute(
            select(entity_merge_events)
            .where(
                entity_merge_events.c.workspace_id == workspace_id,
                or_(
                    entity_merge_events.c.source_entity_id == entity_id,
                    entity_merge_events.c.target_entity_id == entity_id,
                ),
            )
            .order_by(entity_merge_events.c.id)
        )
        return [to_model(EntityMergeEvent, row) for row in rows]

    def papers_touching(self, workspace_id: UUID, entity_ids: Collection[UUID]) -> set[UUID]:
        if not entity_ids:
            return set()
        ids = list(entity_ids)
        by_mention = (
            select(paper_versions.c.paper_id)
            .join(source_spans, source_spans.c.paper_version_id == paper_versions.c.id)
            .join(entity_mentions, entity_mentions.c.evidence_span_id == source_spans.c.id)
            .where(entity_mentions.c.entity_id.in_(ids))
        )
        by_result = (
            select(paper_versions.c.paper_id)
            .join(results, results.c.paper_version_id == paper_versions.c.id)
            .where(or_(results.c.subject_entity_id.in_(ids), results.c.metric_entity_id.in_(ids)))
        )
        by_relationship = (
            select(paper_versions.c.paper_id)
            .join(relationships, relationships.c.paper_version_id == paper_versions.c.id)
            .where(
                relationships.c.object_type == RefType.ENTITY.value,
                relationships.c.object_id.in_(ids),
            )
        )
        by_author = select(paper_authors.c.paper_id).where(
            paper_authors.c.researcher_entity_id.in_(ids)
        )
        rows = self._connection.execute(union(by_mention, by_result, by_relationship, by_author))
        return {row[0] for row in rows}

    def entity_names(
        self, workspace_id: UUID, entity_types: Collection[EntityType] | None = None
    ) -> list[tuple[Entity, list[str]]]:
        statement = select(entities).where(
            entities.c.workspace_id == workspace_id,
            entities.c.status == EntityStatus.ACTIVE.value,
        )
        if entity_types:
            statement = statement.where(entities.c.entity_type.in_([t.value for t in entity_types]))
        found = [
            to_model(Entity, row)
            for row in self._connection.execute(statement.order_by(entities.c.id))
        ]
        aliases = self.aliases_of([entity.id for entity in found])
        return [(entity, aliases.get(entity.id, [])) for entity in found]

    # --------------------------------------------------------------------- projection
    def lock(self, workspace_id: UUID) -> None:
        self._connection.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"kg:{workspace_id}", 0)))
        )

    def projection(self, workspace_id: UUID) -> ProjectionVersion | None:
        row = self._connection.execute(
            select(projection_versions)
            .where(
                projection_versions.c.workspace_id == workspace_id,
                projection_versions.c.projection_name == GRAPH_PROJECTION,
                projection_versions.c.status == ProjectionStatus.CURRENT.value,
            )
            .order_by(projection_versions.c.version.desc())
            .limit(1)
        ).first()
        return to_model(ProjectionVersion, row) if row else None

    def start_projection(self, projection: ProjectionVersion) -> None:
        self._connection.execute(
            insert(projection_versions).values(to_values(projection, projection_versions))
        )

    def promote(self, projection: ProjectionVersion) -> None:
        self._connection.execute(
            update(projection_versions)
            .where(
                projection_versions.c.workspace_id == projection.workspace_id,
                projection_versions.c.projection_name == projection.projection_name,
                projection_versions.c.status == ProjectionStatus.CURRENT.value,
                projection_versions.c.id != projection.id,
            )
            .values(status=ProjectionStatus.STALE.value)
        )
        self._connection.execute(
            update(projection_versions)
            .where(projection_versions.c.id == projection.id)
            .values(
                status=ProjectionStatus.CURRENT.value,
                built_at=projection.built_at,
                details=dict(projection.details),
            )
        )

    def drop_projection_rows(self, projection_version_id: UUID) -> None:
        self._connection.execute(
            delete(kg_edges).where(kg_edges.c.projection_version_id == projection_version_id)
        )
        self._connection.execute(
            delete(kg_nodes).where(kg_nodes.c.projection_version_id == projection_version_id)
        )

    def write_paper(
        self,
        projection_version_id: UUID,
        paper_id: UUID | None,
        nodes: Sequence[GraphNode],
        edges: Sequence[GraphEdge],
    ) -> None:
        owned = (
            kg_edges.c.paper_id == paper_id
            if paper_id is not None
            else kg_edges.c.paper_id.is_(None)
        )
        self._connection.execute(
            delete(kg_edges).where(kg_edges.c.projection_version_id == projection_version_id, owned)
        )
        for start in range(0, len(nodes), _BATCH):
            statement = upsert(kg_nodes).values(
                [to_values(node, kg_nodes) for node in nodes[start : start + _BATCH]]
            )
            self._connection.execute(
                statement.on_conflict_do_update(
                    index_elements=["id"],
                    set_={
                        "label": statement.excluded.label,
                        "properties": statement.excluded.properties,
                        "paper_id": statement.excluded.paper_id,
                    },
                )
            )
        for start in range(0, len(edges), _BATCH):
            self._connection.execute(
                upsert(kg_edges)
                .values([to_values(edge, kg_edges) for edge in edges[start : start + _BATCH]])
                .on_conflict_do_nothing(index_elements=["id"])
            )

    def prune_nodes(self, projection_version_id: UUID) -> int:
        touched = exists().where(
            kg_edges.c.projection_version_id == projection_version_id,
            or_(
                kg_edges.c.source_node_id == kg_nodes.c.id,
                kg_edges.c.target_node_id == kg_nodes.c.id,
            ),
        )
        result = self._connection.execute(
            delete(kg_nodes).where(
                kg_nodes.c.projection_version_id == projection_version_id,
                kg_nodes.c.node_type.not_in([RefType.PAPER.value, RefType.PAPER_VERSION.value]),
                ~touched,
            )
        )
        return result.rowcount

    def update_edge_status(
        self, projection_version_id: UUID, relationship_id: UUID, status: ReviewStatus
    ) -> int:
        result = self._connection.execute(
            update(kg_edges)
            .where(
                kg_edges.c.projection_version_id == projection_version_id,
                kg_edges.c.relationship_id == relationship_id,
            )
            .values(review_status=status.value)
        )
        return result.rowcount

    def get_nodes(
        self, projection_version_id: UUID, ids: Collection[UUID]
    ) -> dict[UUID, GraphNode]:
        if not ids:
            return {}
        rows = self._connection.execute(
            select(kg_nodes).where(
                kg_nodes.c.projection_version_id == projection_version_id,
                kg_nodes.c.id.in_(list(ids)),
            )
        )
        return {row.id: _node(row) for row in rows}

    def get_edges(
        self, projection_version_id: UUID, ids: Collection[UUID]
    ) -> dict[UUID, GraphEdge]:
        if not ids:
            return {}
        rows = self._connection.execute(
            select(kg_edges).where(
                kg_edges.c.projection_version_id == projection_version_id,
                kg_edges.c.id.in_(list(ids)),
            )
        )
        return {row.id: _edge(row) for row in rows}

    def find_nodes(
        self, projection_version_id: UUID, node_type: RefType, canonical_ids: Collection[UUID]
    ) -> dict[UUID, GraphNode]:
        if not canonical_ids:
            return {}
        rows = self._connection.execute(
            select(kg_nodes).where(
                kg_nodes.c.projection_version_id == projection_version_id,
                kg_nodes.c.node_type == node_type.value,
                kg_nodes.c.canonical_id.in_(list(canonical_ids)),
            )
        )
        return {row.canonical_id: _node(row) for row in rows}

    def search_nodes(
        self,
        projection_version_id: UUID,
        *,
        text: str | None,
        node_type: RefType | None,
        entity_type: EntityType | None,
        paper_ids: Collection[UUID] | None,
        limit: int,
    ) -> list[GraphNode]:
        statement = select(kg_nodes).where(
            kg_nodes.c.projection_version_id == projection_version_id
        )
        if text:
            escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            statement = statement.where(kg_nodes.c.label.ilike(f"%{escaped}%", escape="\\"))
        if node_type is not None:
            statement = statement.where(kg_nodes.c.node_type == node_type.value)
        if entity_type is not None:
            statement = statement.where(
                kg_nodes.c.properties["entity_type"].astext == entity_type.value
            )
        if paper_ids is not None:
            statement = statement.where(
                or_(kg_nodes.c.paper_id.is_(None), kg_nodes.c.paper_id.in_(list(paper_ids)))
            )
        rows = self._connection.execute(
            statement.order_by(
                func.length(kg_nodes.c.label), kg_nodes.c.label, kg_nodes.c.id
            ).limit(limit)
        )
        return [_node(row) for row in rows]

    def edges_at(
        self,
        projection_version_id: UUID,
        node_ids: Collection[UUID],
        graph_filter: GraphFilter,
        limit: int,
    ) -> list[GraphEdge]:
        if not node_ids:
            return []
        ids = list(node_ids)
        statement = select(kg_edges).where(
            kg_edges.c.projection_version_id == projection_version_id,
            or_(kg_edges.c.source_node_id.in_(ids), kg_edges.c.target_node_id.in_(ids)),
        )
        if graph_filter.paper_ids is not None:
            statement = statement.where(
                or_(
                    kg_edges.c.paper_id.is_(None),
                    kg_edges.c.paper_id.in_(list(graph_filter.paper_ids)),
                )
            )
        if graph_filter.predicates:
            statement = statement.where(kg_edges.c.predicate.in_(sorted(graph_filter.predicates)))
        if graph_filter.review_statuses:
            statement = statement.where(
                or_(
                    kg_edges.c.review_status.is_(None),
                    kg_edges.c.review_status.in_(
                        sorted(s.value for s in graph_filter.review_statuses)
                    ),
                )
            )
        rows = self._connection.execute(statement.order_by(kg_edges.c.id).limit(limit))
        return [_edge(row) for row in rows]

    def all_nodes(self, projection_version_id: UUID) -> list[GraphNode]:
        rows = self._connection.execute(
            select(kg_nodes)
            .where(kg_nodes.c.projection_version_id == projection_version_id)
            .order_by(kg_nodes.c.id)
        )
        return [_node(row) for row in rows]

    def all_edges(self, projection_version_id: UUID) -> list[GraphEdge]:
        rows = self._connection.execute(
            select(kg_edges)
            .where(kg_edges.c.projection_version_id == projection_version_id)
            .order_by(kg_edges.c.id)
        )
        return [_edge(row) for row in rows]

    def counts(self, projection_version_id: UUID) -> dict[str, dict[str, int]]:
        nodes = self._connection.execute(
            select(kg_nodes.c.node_type, func.count())
            .where(kg_nodes.c.projection_version_id == projection_version_id)
            .group_by(kg_nodes.c.node_type)
        )
        edges = self._connection.execute(
            select(kg_edges.c.predicate, func.count())
            .where(kg_edges.c.projection_version_id == projection_version_id)
            .group_by(kg_edges.c.predicate)
        )
        return {
            "nodes": {row[0]: row[1] for row in nodes},
            "edges": {row[0]: row[1] for row in edges},
        }

    def provenance_problems(self, projection_version_id: UUID) -> list[dict[str, Any]]:
        problems: list[dict[str, Any]] = []
        missing_relationship = self._connection.execute(
            select(kg_edges.c.id, kg_edges.c.relationship_id)
            .outerjoin(relationships, relationships.c.id == kg_edges.c.relationship_id)
            .where(
                kg_edges.c.projection_version_id == projection_version_id,
                kg_edges.c.relationship_id.is_not(None),
                or_(
                    relationships.c.id.is_(None),
                    and_(
                        relationships.c.basis == RelationshipBasis.EVIDENCE.value,
                        ~exists().where(
                            relationship_evidence.c.relationship_id == relationships.c.id
                        ),
                    ),
                    and_(
                        relationships.c.basis == RelationshipBasis.INFERENCE.value,
                        or_(
                            relationships.c.inference_rule.is_(None),
                            relationships.c.inference_inputs.is_(None),
                        ),
                    ),
                    relationships.c.basis != kg_edges.c.basis,
                ),
            )
        )
        problems.extend(
            {"edge_id": str(row.id), "problem": "relationship missing or without its basis",
             "relationship_id": str(row.relationship_id)}
            for row in missing_relationship
        )  # fmt: skip
        missing_citation = self._connection.execute(
            select(kg_edges.c.id, kg_edges.c.citation_id)
            .outerjoin(paper_citations, paper_citations.c.id == kg_edges.c.citation_id)
            .where(
                kg_edges.c.projection_version_id == projection_version_id,
                kg_edges.c.citation_id.is_not(None),
                or_(
                    paper_citations.c.id.is_(None),
                    paper_citations.c.reference_entry_span_id.is_(None),
                    paper_citations.c.resolved_paper_id.is_(None),
                ),
            )
        )
        problems.extend(
            {"edge_id": str(row.id), "problem": "citation missing, unresolved or without its entry",
             "citation_id": str(row.citation_id)}
            for row in missing_citation
        )  # fmt: skip
        record_tables = {
            "paper_version": paper_versions,
            "experiment": experiments,
            "result": results,
            "entity_mention": entity_mentions,
        }
        for record_type, table in record_tables.items():
            rows = self._connection.execute(
                select(kg_edges.c.id, kg_edges.c.record_id).where(
                    kg_edges.c.projection_version_id == projection_version_id,
                    kg_edges.c.record_type == record_type,
                    ~exists().where(table.c.id == kg_edges.c.record_id),
                )
            )
            problems.extend(
                {"edge_id": str(row.id), "problem": f"{record_type} record missing",
                 "record_id": str(row.record_id)}
                for row in rows
            )  # fmt: skip
        return problems
