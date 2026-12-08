"""Derived, rebuildable structures (ontology §8). Nothing here is a source of truth."""

from sqlalchemy import CheckConstraint, Column, Integer, Text, Uuid

from app.domain.vocabulary import (
    Predicate,
    ProjectionStatus,
    RefType,
    RelationshipBasis,
    ReviewStatus,
)
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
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

kg_nodes = define(
    "kg_nodes",
    Scope.WORKSPACE,
    ref("projection_version_id", "projection_versions"),
    enum_column("node_type", RefType),
    Column("canonical_id", Uuid, nullable=False),
    Column("label", Text, nullable=False),
    jsonb("properties", default="{}"),
    uq("projection_version_id", "node_type", "canonical_id", key="canonical"),
)

kg_edges = define(
    "kg_edges",
    Scope.WORKSPACE,
    ref("projection_version_id", "projection_versions"),
    ref("source_node_id", "kg_nodes"),
    ref("target_node_id", "kg_nodes"),
    enum_column("predicate", Predicate),
    # Every edge points back at the canonical record it was built from (invariant I7, ADR-008).
    ref("relationship_id", "relationships", nullable=True),
    ref("citation_id", "paper_citations", nullable=True),
    enum_column("basis", RelationshipBasis),
    enum_column("review_status", ReviewStatus),
    CheckConstraint("num_nonnulls(relationship_id, citation_id) = 1", name="one_canonical_source"),
)
