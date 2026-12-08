"""Extracted research content: questions, claims, conditions (ontology §3.4, §3.5)."""

from sqlalchemy import CheckConstraint, Column, Index, Integer, Numeric, Text, text

from app.domain.vocabulary import (
    ClaimType,
    ConditionValueSource,
    EpistemicStatus,
    Origin,
    QuestionKind,
    ReviewStatus,
    RunStatus,
)
from app.infrastructure.postgres.schema import (
    SELF,
    Item,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    sha256_column,
    timestamp,
    uq,
    user_ref,
)
from app.infrastructure.postgres.tables.evidence import evidence_link


def provenance() -> list[Item]:
    """The provenance block carried by every extracted item (ontology §3.4)."""
    return [
        ref("extraction_run_id", "extraction_runs", nullable=True),
        *enum_column("origin", Origin),
        *enum_column("review_status", ReviewStatus, default=ReviewStatus.PROPOSED),
        ref("superseded_by_id", SELF, nullable=True),
        # Invariant I6: an extracted item always records the run that produced it.
        CheckConstraint(
            "origin <> 'extracted' OR extraction_run_id IS NOT NULL", name="extracted_has_run"
        ),
    ]


extraction_runs = define(
    "extraction_runs",
    Scope.WORKSPACE,
    ref("parse_run_id", "parse_runs"),
    Column("provider", Text, nullable=False),
    Column("model_name", Text, nullable=False),
    Column("model_version", Text),
    Column("prompt_name", Text, nullable=False),
    Column("prompt_version", Text, nullable=False),
    Column("schema_name", Text, nullable=False),
    Column("schema_version", Text, nullable=False),
    # Hash of everything that decides the output (provider, model, prompt, schema, settings).
    # A succeeded run with the same hash over the same parse run is reused, not repeated.
    sha256_column("config_hash"),
    enum_column("status", RunStatus, default=RunStatus.RUNNING),
    jsonb("token_usage"),
    Column("cost_estimate_usd", Numeric(12, 6)),
    jsonb("error"),
    # Verification summary: how many items were proposed, located and accepted.
    jsonb("report"),
    # The extractor's raw output, kept so verification can be repeated and audited.
    Column("output_storage_key", Text),
    timestamp("started_at"),
    timestamp("finished_at"),
    CheckConstraint(
        "(status = 'running') = (finished_at IS NULL)", name="finished_at_matches_status"
    ),
    Index(
        "uq_extraction_runs_succeeded_config",
        "tenant_id",
        "parse_run_id",
        "config_hash",
        unique=True,
        postgresql_where=text("status = 'succeeded'"),
    ),
    mutable=True,
)

condition_sets = define(
    "condition_sets",
    Scope.WORKSPACE,
    # Planned conditions written for an experiment proposal belong to a project.
    ref("project_id", "projects", nullable=True),
    Column("label", Text),
)

conditions = define(
    "conditions",
    Scope.WORKSPACE,
    ref("condition_set_id", "condition_sets"),
    Column("key", Text, nullable=False),
    Column("value_text", Text),
    jsonb("value_normalized"),
    Column("unit", Text),
    enum_column("value_source", ConditionValueSource),
    ref("evidence_span_id", "source_spans", nullable=True),
    Column("inference_basis", Text),
    uq("condition_set_id", "key"),
    CheckConstraint("key ~ '^(custom:)?[a-z][a-z0-9_]*$'", name="key_format"),
    # Invariant I14.
    CheckConstraint(
        "value_source <> 'stated' OR evidence_span_id IS NOT NULL", name="stated_has_evidence"
    ),
    CheckConstraint(
        "value_source <> 'inferred' OR inference_basis IS NOT NULL", name="inferred_has_basis"
    ),
    CheckConstraint(
        "(value_source = 'not_reported') = (value_text IS NULL)",
        name="not_reported_has_no_value",
    ),
)

research_questions = define(
    "research_questions",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    Column("question_text", Text, nullable=False),
    enum_column("question_kind", QuestionKind, default=QuestionKind.PRIMARY),
    provenance(),
    CheckConstraint("length(btrim(question_text)) > 0", name="text_not_blank"),
    mutable=True,
)

research_question_evidence = define(
    "research_question_evidence",
    Scope.WORKSPACE,
    evidence_link("research_question_id", "research_questions"),
    mutable=True,
)

claims = define(
    "claims",
    Scope.WORKSPACE,
    # NULL only for claims that do not come from a paper (human_asserted, system_inferred).
    ref("paper_version_id", "paper_versions", nullable=True),
    # Set for claims asserted by a researcher inside a project (OQ-2).
    ref("project_id", "projects", nullable=True),
    enum_column("claim_type", ClaimType),
    Column("proposition", Text, nullable=False),
    jsonb("subject_ref"),
    Column("predicate", Text),
    jsonb("object_ref"),
    ref("condition_set_id", "condition_sets", nullable=True),
    enum_column("epistemic_status", EpistemicStatus),
    jsonb("qualifiers", default="[]"),
    provenance(),
    CheckConstraint("length(btrim(proposition)) > 0", name="proposition_not_blank"),
    CheckConstraint(
        "paper_version_id IS NOT NULL OR epistemic_status IN ('human_asserted', 'system_inferred')",
        name="paper_claim_has_version",
    ),
    CheckConstraint(
        "epistemic_status <> 'human_asserted' "
        "OR (project_id IS NOT NULL AND paper_version_id IS NULL AND origin = 'human_created')",
        name="human_asserted_is_project_scoped",
    ),
    CheckConstraint(
        "epistemic_status <> 'system_inferred' OR origin = 'system_inferred'",
        name="system_inferred_origin",
    ),
    mutable=True,
)

claim_versions = define(
    "claim_versions",
    Scope.WORKSPACE,
    ref("claim_id", "claims"),
    Column("version_number", Integer, nullable=False),
    enum_column("review_status", ReviewStatus),
    Column("change_kind", Text, nullable=False),
    # Full state of the claim and its evidence links at this point in time.
    jsonb("snapshot", default="{}"),
    uq("claim_id", "version_number"),
    CheckConstraint("version_number >= 1", name="version_number_positive"),
)

claim_evidence = define(
    "claim_evidence",
    Scope.WORKSPACE,
    evidence_link("claim_id", "claims"),
    mutable=True,
)

claim_entities = define(
    "claim_entities",
    Scope.WORKSPACE,
    ref("claim_id", "claims"),
    ref("entity_id", "entities"),
    Column("mention_role", Text, nullable=False, server_default=text("'mention'")),
    uq("claim_id", "entity_id", "mention_role", key="link"),
)

claim_relationships = define(
    "claim_relationships",
    Scope.WORKSPACE,
    ref("claim_id", "claims"),
    ref("relationship_id", "relationships"),
    uq("claim_id", "relationship_id"),
)

claim_reviews = define(
    "claim_reviews",
    Scope.WORKSPACE,
    ref("claim_id", "claims"),
    # NULL when the transition was made by a system verifier.
    user_ref("reviewer_id", nullable=True),
    enum_column("from_status", ReviewStatus),
    enum_column("to_status", ReviewStatus),
    Column("reason", Text),
    Column("actor", Text, nullable=False, server_default=text("'user'")),
    CheckConstraint("actor IN ('user', 'system')", name="actor_valid"),
    CheckConstraint("(actor = 'user') = (reviewer_id IS NOT NULL)", name="user_has_reviewer"),
    CheckConstraint("from_status <> to_status", name="status_changes"),
)
