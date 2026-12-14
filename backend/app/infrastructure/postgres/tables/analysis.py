"""Research analysis owned by a project (ontology §3.8, decision OQ-2)."""

from sqlalchemy import Boolean, CheckConstraint, Column, Index, Integer, Text, Uuid, text

from app.domain.vocabulary import (
    ComparabilityLevel,
    ConflictOrigin,
    ConflictStatus,
    ConflictType,
    EvidenceRole,
    HypothesisOrigin,
    HypothesisStatus,
    ProposalStatus,
    ReviewableType,
    ReviewDecision,
)
from app.infrastructure.postgres.schema import (
    SELF,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    timestamp,
    uq,
    user_ref,
)

_SIDE_A = "(side_a_type || ':' || side_a_id::text) COLLATE \"C\""
_SIDE_B = "(side_b_type || ':' || side_b_id::text) COLLATE \"C\""
# Byte order, so that the database and the application (domain.analysis.conflicts.pair_key)
# put the two sides in the same order under any collation.
PAIR_KEY_RULE = f"pair_key = LEAST({_SIDE_A}, {_SIDE_B}) || '|' || GREATEST({_SIDE_A}, {_SIDE_B})"

coverage_records = define(
    "coverage_records",
    Scope.PROJECT,
    Column("corpus_snapshot_id", Text, nullable=False),
    jsonb("queries", default="[]"),
    jsonb("retrieval_modes", default="[]"),
    jsonb("external_sources", default="[]"),
    Column("papers_considered", Integer, nullable=False),
    Column("limitations", Text, nullable=False),
    CheckConstraint("papers_considered >= 0", name="papers_considered_not_negative"),
)

conflict_assessments = define(
    "conflict_assessments",
    Scope.PROJECT,
    Column("side_a_type", Text, nullable=False),
    Column("side_a_id", Uuid, nullable=False),
    Column("side_b_type", Text, nullable=False),
    Column("side_b_id", Uuid, nullable=False),
    # The two sides in a fixed order, so that a pair is found whichever side was named first.
    Column("pair_key", Text, nullable=False),
    enum_column("origin", ConflictOrigin, default=ConflictOrigin.HUMAN),
    # What the rules propose; the reviewer's decision is conflict_type.
    enum_column("proposed_type", ConflictType, nullable=True),
    enum_column("conflict_type", ConflictType, nullable=True),
    jsonb("matching_conditions", default="[]"),
    jsonb("differing_conditions", default="[]"),
    jsonb("unknown_conditions", default="[]"),
    jsonb("alternative_explanations", default="[]"),
    # The sides as they were analysed, the comparability, and the rules that decided.
    jsonb("analysis", default="{}"),
    enum_column("status", ConflictStatus, default=ConflictStatus.CANDIDATE),
    Column("decision", Text),
    Column("decision_rationale", Text),
    user_ref("decided_by", nullable=True),
    timestamp("decided_at"),
    # History: a revised assessment is a new row that points at the one it replaces.
    ref("supersedes_id", SELF, Scope.PROJECT, nullable=True),
    # False once a revision replaced this assessment.
    Column("is_current", Boolean, nullable=False, server_default=text("true")),
    # Invariant I9: conflicts are assessed between claims or results, never between papers.
    CheckConstraint(
        "side_a_type IN ('claim', 'result') AND side_b_type IN ('claim', 'result')",
        name="sides_are_claims_or_results",
    ),
    CheckConstraint(
        "(side_a_type, side_a_id) <> (side_b_type, side_b_id)", name="sides_are_distinct"
    ),
    CheckConstraint(
        "status <> 'assessed' OR (conflict_type IS NOT NULL AND decision IS NOT NULL "
        "AND decided_by IS NOT NULL AND decided_at IS NOT NULL)",
        name="assessed_has_decision",
    ),
    CheckConstraint(PAIR_KEY_RULE, name="pair_key_matches_sides"),
    # One current assessment per pair; a history is a line, never a tree.
    Index(
        "uq_conflict_assessments_current_pair",
        "tenant_id",
        "project_id",
        "pair_key",
        unique=True,
        postgresql_where=text("is_current"),
    ),
    Index(
        "uq_conflict_assessments_one_successor",
        "supersedes_id",
        unique=True,
        postgresql_where=text("supersedes_id IS NOT NULL"),
    ),
    # Triggers (migration 0007): an assessment starts as a candidate, moves candidate ->
    # under_review -> assessed | dismissed, a dismissal needs a reason, a decided assessment is
    # final, and nothing is deleted.
    mutable=True,
)

conflict_assessment_evidence = define(
    "conflict_assessment_evidence",
    Scope.PROJECT,
    ref("conflict_assessment_id", "conflict_assessments", Scope.PROJECT),
    ref("evidence_span_id", "source_spans"),
    Column("side", Text, nullable=False),
    enum_column("evidence_role", EvidenceRole),
    uq("conflict_assessment_id", "evidence_span_id", "side", key="link"),
    CheckConstraint("side IN ('a', 'b')", name="side_valid"),
)

hypotheses = define(
    "hypotheses",
    Scope.PROJECT,
    enum_column("origin", HypothesisOrigin),
    ref("generating_run_id", "research_runs", Scope.PROJECT, nullable=True),
    Column("statement", Text, nullable=False),
    Column("motivation", Text),
    Column("null_hypothesis", Text),
    Column("null_not_applicable_reason", Text),
    jsonb("assumptions", default="[]"),
    Column("predicted_observation", Text),
    ref("coverage_record_id", "coverage_records", Scope.PROJECT, nullable=True),
    # When counterevidence was searched for, even if nothing was found (invariant I8).
    timestamp("counterevidence_searched_at"),
    jsonb("feasibility", default="{}"),
    # What a drafted hypothesis was drafted from: a candidate gap or a conflict assessment.
    jsonb("basis", default="{}"),
    enum_column("status", HypothesisStatus, default=HypothesisStatus.DRAFT),
    CheckConstraint("length(btrim(statement)) > 0", name="statement_not_blank"),
    CheckConstraint(
        "origin <> 'system_generated' OR generating_run_id IS NOT NULL",
        name="generated_has_run",
    ),
    CheckConstraint(
        "status = 'draft' OR null_hypothesis IS NOT NULL OR null_not_applicable_reason IS NOT NULL",
        name="null_hypothesis_addressed",
    ),
    # Invariant I8 (the falsification-criterion half is a deferred trigger, see the migration).
    CheckConstraint(
        "status <> 'accepted' OR (coverage_record_id IS NOT NULL "
        "AND counterevidence_searched_at IS NOT NULL)",
        name="accepted_has_coverage_and_counterevidence_search",
    ),
    # Triggers (migrations 0002 and 0007): a hypothesis starts as a draft or proposed, follows
    # ontology §5.4, is accepted only with a prediction (E1), a falsification criterion (I8)
    # and a person's approving review (E4), cannot be edited under review, and is never deleted.
    mutable=True,
)

hypothesis_evidence = define(
    "hypothesis_evidence",
    Scope.PROJECT,
    ref("hypothesis_id", "hypotheses", Scope.PROJECT),
    enum_column("evidence_role", EvidenceRole),
    ref("evidence_span_id", "source_spans", nullable=True),
    ref("claim_id", "claims", nullable=True),
    ref("result_id", "results", nullable=True),
    Column("note", Text),
    CheckConstraint(
        "num_nonnulls(evidence_span_id, claim_id, result_id) = 1", name="exactly_one_target"
    ),
)

experiment_proposals = define(
    "experiment_proposals",
    Scope.PROJECT,
    ref("hypothesis_id", "hypotheses", Scope.PROJECT),
    Column("design_summary", Text, nullable=False),
    ref("condition_set_id", "condition_sets", nullable=True),
    jsonb("datasets", default="[]"),
    jsonb("metrics", default="[]"),
    jsonb("controls", default="[]"),
    jsonb("seeds", default="[]"),
    jsonb("compute_estimate", default="{}"),
    enum_column("status", ProposalStatus, default=ProposalStatus.DRAFT),
    mutable=True,
)

experiment_baselines = define(
    "experiment_baselines",
    Scope.PROJECT,
    ref("experiment_proposal_id", "experiment_proposals", Scope.PROJECT),
    ref("baseline_entity_id", "entities"),
    ref("reported_result_id", "results", nullable=True),
    enum_column("comparability", ComparabilityLevel, nullable=True),
    Column("notes", Text),
)

falsification_criteria = define(
    "falsification_criteria",
    Scope.PROJECT,
    ref("hypothesis_id", "hypotheses", Scope.PROJECT),
    Column("observable_outcome", Text, nullable=False),
    Column("decision_rule", Text, nullable=False),
    ref("experiment_proposal_id", "experiment_proposals", Scope.PROJECT, nullable=True),
)

human_reviews = define(
    "human_reviews",
    Scope.WORKSPACE,
    ref("project_id", "projects", nullable=True),
    enum_column("object_type", ReviewableType),
    Column("object_id", Uuid, nullable=False),
    user_ref("reviewer_id"),
    enum_column("decision", ReviewDecision),
    Column("rationale", Text),
)
