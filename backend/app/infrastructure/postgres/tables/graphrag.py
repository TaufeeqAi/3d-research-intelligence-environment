"""The GraphRAG community index (ADR-013): derived from the graph projection and rebuildable.

A build records what produced it (configuration, versions, input fingerprint) and what it cost.
Communities and members are written once, with their build, and deleted with it when older
builds are pruned; nothing else changes them.
"""

from sqlalchemy import CheckConstraint, Column, Double, Index, Integer, Text, Uuid, text

from app.domain.graphrag.models import NodeType
from app.domain.vocabulary import IndexBuildStatus, ReportKind
from app.infrastructure.postgres.schema import (
    SELF,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    timestamp,
    uq,
)

graphrag_indexes = define(
    "graphrag_indexes",
    Scope.WORKSPACE,
    Column("version", Integer, nullable=False),
    enum_column("status", IndexBuildStatus, default=IndexBuildStatus.REQUESTED),
    ref("projection_version_id", "projection_versions", nullable=True),
    jsonb("configuration", default="{}"),
    jsonb("versions", default="{}"),
    Column("input_fingerprint", Text),
    jsonb("counts", default="{}"),
    jsonb("usage", default="{}"),
    jsonb("error"),
    timestamp("started_at"),
    timestamp("finished_at"),
    timestamp("stale_since"),
    uq("tenant_id", "workspace_id", "version", key="version"),
    CheckConstraint("version >= 1", name="version_positive"),
    CheckConstraint(
        "input_fingerprint IS NULL OR input_fingerprint ~ '^[0-9a-f]{64}$'",
        name="input_fingerprint_is_sha256",
    ),
    CheckConstraint(
        "status NOT IN ('current', 'superseded', 'skipped') OR input_fingerprint IS NOT NULL",
        name="finished_has_fingerprint",
    ),
    CheckConstraint("(status = 'failed') = (error IS NOT NULL)", name="failed_has_error"),
    # One current build per workspace, and at most one waiting or running.
    Index(
        "uq_graphrag_indexes_current",
        "tenant_id",
        "workspace_id",
        unique=True,
        postgresql_where=text("status = 'current'"),
    ),
    Index(
        "uq_graphrag_indexes_active",
        "tenant_id",
        "workspace_id",
        unique=True,
        postgresql_where=text("status IN ('requested', 'building')"),
    ),
    mutable=True,
)

graphrag_communities = define(
    "graphrag_communities",
    Scope.WORKSPACE,
    ref("index_id", "graphrag_indexes"),
    Column("level", Integer, nullable=False),
    ref("parent_id", SELF, nullable=True),
    Column("ordinal", Integer, nullable=False),
    Column("title", Text, nullable=False),
    Column("summary", Text, nullable=False),
    # [{text, relationship_ids, citation_ids, evidence_span_ids, paper_ids}]
    jsonb("findings", default="[]"),
    enum_column("report_kind", ReportKind),
    Column("paper_count", Integer, nullable=False),
    Column("entity_count", Integer, nullable=False),
    Column("weight", Double, nullable=False),
    uq("index_id", "level", "ordinal", key="position"),
    CheckConstraint("level >= 0 AND ordinal >= 0", name="position_not_negative"),
    CheckConstraint("paper_count >= 0 AND entity_count >= 0", name="counts_not_negative"),
    CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
    CheckConstraint("jsonb_typeof(findings) = 'array'", name="findings_is_array"),
)

graphrag_community_members = define(
    "graphrag_community_members",
    Scope.WORKSPACE,
    ref("index_id", "graphrag_indexes"),
    ref("community_id", "graphrag_communities"),
    enum_column("node_type", NodeType),
    Column("canonical_id", Uuid, nullable=False),
    Column("label", Text, nullable=False),
    Column("entity_type", Text),
    Column("weight", Double, nullable=False),
    uq("community_id", "node_type", "canonical_id", key="member"),
    # Local search starts from nodes and asks which communities hold them.
    Index("ix_graphrag_community_members_node", "index_id", "node_type", "canonical_id"),
)
