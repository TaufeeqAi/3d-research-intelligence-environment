"""Execution records, registries, audit trail and the transactional outbox (ontology §3.9)."""

from sqlalchemy import CheckConstraint, Column, Index, Integer, Text, Uuid, text

from app.domain.vocabulary import (
    ActorKind,
    FailureClass,
    IngestionState,
    RunStatus,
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

ingestion_jobs = define(
    "ingestion_jobs",
    Scope.WORKSPACE,
    ref("asset_id", "document_assets"),
    enum_column("state", IngestionState, default=IngestionState.UPLOADED),
    enum_column("failed_stage", IngestionState, nullable=True),
    enum_column("failure_class", FailureClass, nullable=True),
    Column("attempt_count", Integer, nullable=False, server_default=text("0")),
    jsonb("error"),
    CheckConstraint("attempt_count >= 0", name="attempt_count_not_negative"),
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
research_runs = define("research_runs", Scope.PROJECT, _run_columns())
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
    CheckConstraint("(actor_kind = 'user') = (actor_id IS NOT NULL)", name="user_actor_has_id"),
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
    Index(
        "ix_outbox_events_pending",
        "created_at",
        postgresql_where=text("processed_at IS NULL"),
    ),
)
