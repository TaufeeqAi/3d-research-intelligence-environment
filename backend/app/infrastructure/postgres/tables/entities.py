"""Entities, their names and typed relationships (ontology §3.7, §4)."""

from sqlalchemy import Boolean, CheckConstraint, Column, Index, Numeric, Text, Uuid, text

from app.domain.vocabulary import (
    AliasKind,
    EntityStatus,
    EntityType,
    Predicate,
    RefType,
    RelationshipBasis,
)
from app.infrastructure.postgres.schema import (
    SELF,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    uq,
    user_ref,
)
from app.infrastructure.postgres.tables.evidence import evidence_link
from app.infrastructure.postgres.tables.extraction import provenance

entities = define(
    "entities",
    Scope.WORKSPACE,
    enum_column("entity_type", EntityType),
    Column("canonical_name", Text, nullable=False),
    Column("description", Text),
    enum_column("status", EntityStatus, default=EntityStatus.ACTIVE),
    # A merge never deletes the source entity; it redirects it, so the merge can be undone.
    ref("merged_into_id", SELF, nullable=True),
    CheckConstraint("length(btrim(canonical_name)) > 0", name="name_not_blank"),
    CheckConstraint("(status = 'merged') = (merged_into_id IS NOT NULL)", name="merged_has_target"),
    CheckConstraint("merged_into_id IS NULL OR merged_into_id <> id", name="not_merged_into_self"),
    Index(
        "uq_entities_active_name",
        "tenant_id",
        "workspace_id",
        "entity_type",
        text("lower(canonical_name)"),
        unique=True,
        postgresql_where=text("status = 'active'"),
    ),
    mutable=True,
)

entity_aliases = define(
    "entity_aliases",
    Scope.WORKSPACE,
    ref("entity_id", "entities"),
    Column("alias_text", Text, nullable=False),
    enum_column("alias_kind", AliasKind, default=AliasKind.OTHER),
    ref("evidence_span_id", "source_spans", nullable=True),
    uq("entity_id", "alias_text"),
)

entity_identifiers = define(
    "entity_identifiers",
    Scope.WORKSPACE,
    ref("entity_id", "entities"),
    # For example orcid, ror, doi, github, huggingface, wikidata.
    Column("scheme", Text, nullable=False),
    Column("value", Text, nullable=False),
    uq("tenant_id", "workspace_id", "scheme", "value", key="scheme_value"),
)

entity_mentions = define(
    "entity_mentions",
    Scope.WORKSPACE,
    ref("entity_id", "entities"),
    ref("evidence_span_id", "source_spans"),
    Column("surface_text", Text, nullable=False),
    # How strongly the resolver matched the mention to the entity. Not a probability of truth.
    Column("resolution_score", Numeric),
    ref("extraction_run_id", "extraction_runs", nullable=True),
    uq("entity_id", "evidence_span_id"),
)

entity_merge_events = define(
    "entity_merge_events",
    Scope.WORKSPACE,
    ref("source_entity_id", "entities"),
    ref("target_entity_id", "entities"),
    Column("reason", Text, nullable=False),
    Column("reversible", Boolean, nullable=False, server_default=text("true")),
    # Set on the event that undoes an earlier merge.
    ref("reverts_event_id", SELF, nullable=True),
    CheckConstraint("source_entity_id <> target_entity_id", name="distinct_entities"),
)

relationships = define(
    "relationships",
    Scope.WORKSPACE,
    enum_column("subject_type", RefType),
    Column("subject_id", Uuid, nullable=False),
    enum_column("predicate", Predicate),
    enum_column("object_type", RefType),
    Column("object_id", Uuid, nullable=False),
    jsonb("qualifiers", default="{}"),
    enum_column("basis", RelationshipBasis),
    Column("inference_rule", Text),
    jsonb("inference_inputs"),
    user_ref("reviewer_id", nullable=True),
    provenance(),
    # The paper version a derived relationship was read from, and the rule that derived it
    # (e.g. "relations-1/reports"). Both are null for a relationship a person asserted.
    ref("paper_version_id", "paper_versions", nullable=True),
    Column("derivation", Text),
    CheckConstraint("derivation IS NULL OR origin <> 'human_created'", name="derived_not_human"),
    # One derived relationship per rule, run and pair: deriving again writes nothing new.
    Index(
        "uq_relationships_derived",
        "tenant_id",
        "workspace_id",
        "extraction_run_id",
        "derivation",
        "subject_id",
        "object_id",
        unique=True,
        postgresql_where=text("derivation IS NOT NULL"),
    ),
    # Invariant I4 (the evidence-basis half is a deferred trigger, see the migration).
    CheckConstraint(
        "basis <> 'inference' OR (inference_rule IS NOT NULL AND inference_inputs IS NOT NULL)",
        name="inference_has_rule_and_inputs",
    ),
    CheckConstraint("basis <> 'human' OR reviewer_id IS NOT NULL", name="human_has_reviewer"),
    # RELATED_TO is never presented as a scientific claim (ontology §4).
    CheckConstraint(
        "predicate <> 'RELATED_TO' OR basis = 'inference'", name="related_to_is_inference"
    ),
    Index("ix_relationships_subject", "subject_type", "subject_id"),
    Index("ix_relationships_object", "object_type", "object_id"),
    mutable=True,
)

relationship_evidence = define(
    "relationship_evidence",
    Scope.WORKSPACE,
    evidence_link("relationship_id", "relationships"),
    mutable=True,
)
