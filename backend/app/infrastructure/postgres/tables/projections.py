"""Derived, rebuildable structures (ontology §8). Nothing here is a source of truth."""

from sqlalchemy import CheckConstraint, Column, Index, Integer, Text, Uuid

from app.domain.vocabulary import (
    ChunkType,
    GraphRecordType,
    Predicate,
    ProjectionStatus,
    RefType,
    RelationshipBasis,
    ReviewStatus,
    SectionKind,
    StructuralPredicate,
)
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    sha256_column,
    timestamp,
    uq,
)

projection_versions = define(
    "projection_versions",
    Scope.WORKSPACE,
    Column("projection_name", Text, nullable=False),
    Column("version", Integer, nullable=False),
    enum_column("status", ProjectionStatus, default=ProjectionStatus.BUILDING),
    timestamp("built_at"),
    jsonb("details", default="{}"),
    uq("tenant_id", "workspace_id", "projection_name", "version", key="name_version"),
    mutable=True,
)

# Retrieval units cut from one parse run. The vector index holds their vectors and identifiers;
# the text is read from here, under row-level security, when a search result is shown. Chunks
# are rebuilt from the stored parse output, so they may be deleted and written again.
document_chunks = define(
    "document_chunks",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    ref("parse_run_id", "parse_runs"),
    ref("section_id", "document_sections", nullable=True),
    ref("table_id", "document_tables", nullable=True),
    Column("chunker_version", Text, nullable=False),
    Column("ordinal", Integer, nullable=False),
    enum_column("chunk_type", ChunkType),
    enum_column("section_kind", SectionKind, nullable=True),
    Column("heading_text", Text),
    Column("page_start", Integer, nullable=False),
    Column("page_end", Integer, nullable=False),
    # Offsets into the parse run's text layer; a table chunk has none.
    Column("char_start", Integer),
    Column("char_end", Integer),
    Column("text", Text, nullable=False),
    sha256_column("content_hash"),
    uq("parse_run_id", "chunker_version", "ordinal", key="position"),
    CheckConstraint("ordinal >= 0", name="ordinal_not_negative"),
    CheckConstraint("page_start >= 1 AND page_end >= page_start", name="pages_valid"),
    CheckConstraint(
        "(char_start IS NULL) = (char_end IS NULL) "
        "AND (char_start IS NULL OR (char_start >= 0 AND char_end > char_start))",
        name="offsets_valid",
    ),
    CheckConstraint("chunk_type <> 'text' OR char_start IS NOT NULL", name="text_has_offsets"),
    CheckConstraint("chunk_type <> 'table' OR table_id IS NOT NULL", name="table_has_table"),
    CheckConstraint("length(btrim(text)) > 0", name="text_not_blank"),
)

kg_nodes = define(
    "kg_nodes",
    Scope.WORKSPACE,
    ref("projection_version_id", "projection_versions"),
    enum_column("node_type", RefType),
    Column("canonical_id", Uuid, nullable=False),
    Column("label", Text, nullable=False),
    jsonb("properties", default="{}"),
    # The paper a node belongs to (paper, version, experiment, result); null for an entity.
    # A project traverses only the nodes of its own papers.
    ref("paper_id", "papers", nullable=True),
    uq("projection_version_id", "node_type", "canonical_id", key="canonical"),
)

_ONTOLOGY_PREDICATES = ", ".join(f"'{p.value}'" for p in Predicate)
_STRUCTURAL_PREDICATES = ", ".join(f"'{p.value}'" for p in StructuralPredicate)

kg_edges = define(
    "kg_edges",
    Scope.WORKSPACE,
    ref("projection_version_id", "projection_versions"),
    ref("source_node_id", "kg_nodes"),
    ref("target_node_id", "kg_nodes"),
    Column("predicate", Text, nullable=False),
    CheckConstraint(
        f"predicate IN ({_ONTOLOGY_PREDICATES}) OR predicate IN ({_STRUCTURAL_PREDICATES})",
        name="predicate_valid",
    ),
    # Every edge points back at the canonical record it was built from (invariant I7, ADR-008):
    # a relationship, a citation, or for a structural edge the record it restates.
    ref("relationship_id", "relationships", nullable=True),
    ref("citation_id", "paper_citations", nullable=True),
    enum_column("record_type", GraphRecordType, nullable=True),
    Column("record_id", Uuid),
    # Copied from the relationship or citation. A structural edge states nothing, so has neither.
    enum_column("basis", RelationshipBasis, nullable=True),
    enum_column("review_status", ReviewStatus, nullable=True),
    # The paper whose records the edge was built from; null for an edge between two entities.
    ref("paper_id", "papers", nullable=True),
    jsonb("qualifiers", default="{}"),
    CheckConstraint(
        "num_nonnulls(relationship_id, citation_id, record_id) = 1", name="one_canonical_source"
    ),
    CheckConstraint("(record_type IS NULL) = (record_id IS NULL)", name="record_has_type"),
    CheckConstraint(
        "(record_id IS NULL) = (basis IS NOT NULL AND review_status IS NOT NULL)",
        name="statement_has_status",
    ),
    Index("ix_kg_edges_version_source", "projection_version_id", "source_node_id"),
    Index("ix_kg_edges_version_target", "projection_version_id", "target_node_id"),
)
