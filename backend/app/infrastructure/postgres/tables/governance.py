"""Execution records, registries, audit trail and the transactional outbox (ontology §3.9)."""

from sqlalchemy import CheckConstraint, Column, Index, Integer, Text, Uuid, text

from app.domain.vocabulary import (
    ActorKind,
    FailureClass,
    IngestionState,
    ResearchWorkflow,
    RunStatus,
    VerificationStatus,
)
from app.infrastructure.postgres.schema import (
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

# The states that hold a job in the pipeline. At most one such job exists per paper version.
UNFINISHED_INGESTION_STATES = ", ".join(
    f"'{state.value}'"
    for state in IngestionState
    if state not in {IngestionState.COMPLETED, IngestionState.FAILED, IngestionState.CANCELLED}
)
# The states a worker may pick up: every working stage, and a retry waiting for its time.
READY_INGESTION_STATES = ", ".join(
    f"'{state.value}'"
    for state in IngestionState
    if state
    not in {
        IngestionState.COMPLETED,
        IngestionState.FAILED,
        IngestionState.CANCELLED,
        IngestionState.NEEDS_REVIEW,
    }
)

ingestion_jobs = define(
    "ingestion_jobs",
    Scope.WORKSPACE,
    ref("asset_id", "document_assets"),
    ref("paper_version_id", "paper_versions"),
    enum_column("state", IngestionState, default=IngestionState.UPLOADED),
    enum_column("failed_stage", IngestionState, nullable=True),
    enum_column("failure_class", FailureClass, nullable=True),
    Column("attempt_count", Integer, nullable=False, server_default=text("0")),
    jsonb("error"),
    # Identifiers produced by finished stages (parse run, extraction run, artifacts), so a retry
    # resumes at the failed stage with what came before it.
    jsonb("stage_outputs", default="{}"),
    # What the requester asked for (e.g. whether the paper title may come from the document).
    jsonb("options", default="{}"),
    # Earliest time a worker may pick the job up (backoff after a retryable failure).
    timestamp("available_at", nullable=False),
    # The worker holding the job, until when. An expired lease lets another worker take over.
    Column("lease_owner", Text),
    timestamp("lease_expires_at"),
    timestamp("finished_at"),
    CheckConstraint("attempt_count >= 0", name="attempt_count_not_negative"),
    CheckConstraint("(lease_owner IS NULL) = (lease_expires_at IS NULL)", name="lease_complete"),
    CheckConstraint(
        "(state IN ('COMPLETED', 'FAILED', 'CANCELLED')) = (finished_at IS NOT NULL)",
        name="finished_at_matches_state",
    ),
    Index(
        "uq_ingestion_jobs_unfinished_version",
        "tenant_id",
        "paper_version_id",
        unique=True,
        postgresql_where=text(f"state IN ({UNFINISHED_INGESTION_STATES})"),
    ),
    Index(
        "ix_ingestion_jobs_ready",
        "available_at",
        postgresql_where=text(f"state IN ({READY_INGESTION_STATES})"),
    ),
    mutable=True,
)


def _run_columns() -> list[Item]:
    return [
        *enum_column("status", RunStatus, default=RunStatus.RUNNING),
        jsonb("configuration", default="{}"),
        jsonb("inputs", default="{}"),
        jsonb("outputs"),
        # Versions of every model, prompt, schema, parser and index used.
        jsonb("versions", default="{}"),
        jsonb("error"),
        timestamp("started_at"),
        timestamp("finished_at"),
    ]


retrieval_runs = define("retrieval_runs", Scope.PROJECT, _run_columns())
research_runs = define(
    "research_runs",
    Scope.PROJECT,
    _run_columns(),
    enum_column("workflow", ResearchWorkflow, default=ResearchWorkflow.ANSWER),
    Index("ix_research_runs_workflow", "project_id", "workflow"),
)
# The evidence bundle of an answer (Evidence Policy §7): one row per citation of a statement,
# pointing at the span it cites, with the verification layers it passed. Written once.
research_run_citations = define(
    "research_run_citations",
    Scope.PROJECT,
    ref("research_run_id", "research_runs", Scope.PROJECT),
    ref("evidence_span_id", "source_spans"),
    Column("statement_ordinal", Integer, nullable=False),
    Column("ordinal", Integer, nullable=False),
    enum_column("verification_status", VerificationStatus),
    jsonb("verification_details", default="{}"),
    uq("research_run_id", "statement_ordinal", "ordinal", key="position"),
    CheckConstraint("statement_ordinal >= 0 AND ordinal >= 0", name="ordinals_not_negative"),
)
evaluation_runs = define(
    "evaluation_runs",
    Scope.TENANT,
    Column("suite", Text, nullable=False),
    _run_columns(),
)

# Registries describe the deployed system, not tenant data, so they are global and read-mostly.
model_registry = define(
    "model_registry",
    Scope.GLOBAL,
    Column("provider", Text, nullable=False),
    Column("model_name", Text, nullable=False),
    Column("model_version", Text, nullable=False),
    Column("purpose", Text, nullable=False),
    jsonb("configuration", default="{}"),
    uq("provider", "model_name", "model_version", key="identity"),
)

prompt_registry = define(
    "prompt_registry",
    Scope.GLOBAL,
    Column("name", Text, nullable=False),
    Column("version", Text, nullable=False),
    Column("template", Text, nullable=False),
    sha256_column("content_hash"),
    uq("name", "version"),
)

schema_registry = define(
    "schema_registry",
    Scope.GLOBAL,
    Column("name", Text, nullable=False),
    Column("version", Text, nullable=False),
    jsonb("json_schema", default="{}"),
    sha256_column("content_hash"),
    uq("name", "version"),
)

audit_events = define(
    "audit_events",
    Scope.TENANT,
    Column("workspace_id", Uuid),
    Column("project_id", Uuid),
    enum_column("actor_kind", ActorKind),
    user_ref("actor_id", nullable=True),
    Column("action", Text, nullable=False),
    Column("object_type", Text, nullable=False),
    Column("object_id", Uuid),
    Column("request_id", Text),
    jsonb("before_summary"),
    jsonb("after_summary"),
    # The API token a program acted with for this person (ADR-035). NULL: the person did it.
    Column("api_token_id", Uuid),
    CheckConstraint("(actor_kind = 'user') = (actor_id IS NOT NULL)", name="user_actor_has_id"),
    CheckConstraint("api_token_id IS NULL OR actor_kind = 'user'", name="token_acts_for_a_person"),
    Index("ix_audit_events_object", "tenant_id", "object_type", "object_id"),
    Index("ix_audit_events_created_at", "tenant_id", "created_at"),
)

outbox_events = define(
    "outbox_events",
    Scope.TENANT,
    Column("workspace_id", Uuid),
    Column("event_type", Text, nullable=False),
    Column("aggregate_type", Text, nullable=False),
    Column("aggregate_id", Uuid, nullable=False),
    jsonb("payload", default="{}"),
    timestamp("processed_at"),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("last_error", Text),
    # Set while a relay worker delivers the event; an expired lease is picked up again.
    Column("lease_owner", Text),
    timestamp("lease_expires_at"),
    # Earliest time of the next delivery attempt after a failure.
    timestamp("available_at"),
    # Set when no attempt could deliver the event: it is not handed out again and does not hold
    # back later events of its aggregate, until it is queued again.
    timestamp("failed_at"),
    CheckConstraint("failed_at IS NULL OR processed_at IS NULL", name="failed_not_processed"),
    Index(
        "ix_outbox_events_failed",
        "failed_at",
        postgresql_where=text("failed_at IS NOT NULL"),
    ),
    Index(
        "ix_outbox_events_pending",
        "created_at",
        postgresql_where=text("processed_at IS NULL"),
    ),
    # Events of one aggregate are delivered in order; this finds an earlier pending one.
    Index(
        "ix_outbox_events_aggregate_pending",
        "tenant_id",
        "aggregate_id",
        "created_at",
        postgresql_where=text("processed_at IS NULL"),
    ),
)
