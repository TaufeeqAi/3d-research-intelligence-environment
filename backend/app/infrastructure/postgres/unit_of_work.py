"""Tenant-scoped transactions over PostgreSQL.

Every unit of work is one transaction that first tells the database which tenant it belongs to.
Row-level security then confines every statement to that tenant (invariant I5), whatever the
query says. The tenant comes from the authenticated principal, never from request data.
"""

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any
from uuid import UUID

import structlog
from sqlalchemy import Connection, Engine, insert, select, text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.application.observation import TRACEPARENT
from app.core.metrics import count_boundary_violation
from app.core.telemetry import current_traceparent
from app.domain.common.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    InvariantViolationError,
    PermissionDeniedError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal, TokenGrant
from app.domain.identity.policy import Permission
from app.domain.identity.tokens import StoredToken, TokenRefusal
from app.domain.vocabulary import ActorKind, RecordStatus, Role
from app.infrastructure.postgres.outages import outages_reported
from app.infrastructure.postgres.repositories.access import PostgresAccessRepository
from app.infrastructure.postgres.repositories.ai import PostgresAiSettingsRepository
from app.infrastructure.postgres.repositories.analysis import PostgresAnalysisRepository
from app.infrastructure.postgres.repositories.claims import PostgresClaimRepository
from app.infrastructure.postgres.repositories.extraction import PostgresExtractionRepository
from app.infrastructure.postgres.repositories.graph import PostgresGraphRepository
from app.infrastructure.postgres.repositories.graphrag import PostgresGraphRagRepository
from app.infrastructure.postgres.repositories.identity import PostgresIdentityRepository
from app.infrastructure.postgres.repositories.ingestion import PostgresIngestionRepository
from app.infrastructure.postgres.repositories.library import PostgresLibraryRepository
from app.infrastructure.postgres.repositories.lifecycle import PostgresLifecycleRepository
from app.infrastructure.postgres.repositories.overview import PostgresOverviewRepository
from app.infrastructure.postgres.repositories.retrieval import PostgresRetrievalRepository
from app.infrastructure.postgres.tables.governance import audit_events, outbox_events
from app.infrastructure.postgres.tables.identity import memberships, users

_SET_TENANT = text("SELECT set_config('app.tenant_id', :tenant_id, true)")

_UNIQUE_MESSAGES = {
    "uq_workspaces_organization_name": "a workspace with this name already exists",
    "uq_projects_workspace_name": "a project with this name already exists in the workspace",
    "uq_paper_identifiers_scheme_value": "this identifier already belongs to another paper",
    "uq_paper_versions_content_hash": "these bytes are already registered as a paper version",
    "uq_claim_evidence_link": "this span is already linked to the claim in that role",
    "uq_claim_versions_claim_id_version_number": (
        "the claim was changed by someone else; read it again and retry"
    ),
    "uq_ingestion_jobs_unfinished_version": (
        "this paper version is already being ingested; wait for that job or cancel it"
    ),
    "uq_extraction_runs_succeeded_config": (
        "an identical extraction of this parse has already succeeded"
    ),
    "uq_deletion_requests_active_target": "this is already waiting to be deleted",
    "uq_data_exports_unfinished": "an export of this is already being prepared",
}
_INVALID_VALUE_STATES = frozenset({"23502", "22001", "22003", "22007", "22008", "22P02", "22021"})


def translate(error: DBAPIError) -> DomainError | None:
    """Map a database error onto a domain error, or None when it is not the caller's fault.

    Only the primary message is used. The detail line of a PostgreSQL error can contain row
    values, which must not reach a client.
    """
    original = error.orig
    sqlstate = getattr(original, "sqlstate", None)
    diagnostics = getattr(original, "diag", None)
    constraint = getattr(diagnostics, "constraint_name", None)
    message = getattr(diagnostics, "message_primary", None) or "the data violates a rule"

    if sqlstate == "23505":
        return ConflictError(
            _UNIQUE_MESSAGES.get(constraint or "", "a record with the same key already exists")
        )
    if sqlstate == "23503":
        if message.startswith("invariant"):
            return InvariantViolationError(message)
        return InvalidInputError("the request refers to a record that does not exist here")
    if sqlstate == "23514":
        if constraint:
            return InvariantViolationError(f"the data violates the rule {constraint}")
        return InvariantViolationError(message)
    if sqlstate == "42501":
        # The tenant comes from the session, so only a defect in this backend gets here.
        count_boundary_violation("row_level_security")
        return PermissionDeniedError("this change is outside the caller's tenant")
    if sqlstate in _INVALID_VALUE_STATES:
        return InvalidInputError("a value in the request is missing, too long or malformed")
    return None


class PostgresActivityLog:
    """Writes the audit trail and the outbox in the transaction that makes the change."""

    def __init__(self, connection: Connection, tenant_id: UUID) -> None:
        self._connection = connection
        self._tenant_id = tenant_id

    def record(
        self,
        *,
        actor: Principal | None,
        action: str,
        object_type: str,
        object_id: UUID,
        workspace_id: UUID | None = None,
        project_id: UUID | None = None,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
    ) -> UUID:
        """Record the change and queue its event; returns the event's id. No actor: the system."""
        if actor is not None and actor.tenant_id != self._tenant_id:
            raise PermissionDeniedError("this change is outside the caller's tenant")
        actor_id = actor.user_id if actor is not None else None
        request_id = structlog.contextvars.get_contextvars().get("request_id")
        self._connection.execute(
            insert(audit_events).values(
                id=new_id(),
                tenant_id=self._tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                actor_kind=(ActorKind.USER if actor is not None else ActorKind.SYSTEM).value,
                actor_id=actor_id,
                api_token_id=actor.token.token_id if actor and actor.token else None,
                action=action,
                object_type=object_type,
                object_id=object_id,
                request_id=request_id,
                before_summary=dict(before) if before is not None else None,
                after_summary=dict(after) if after is not None else None,
                created_by=actor_id,
            )
        )
        event_id = new_id()
        # Whoever delivers the event continues the trace of this change (ADR-015).
        traceparent = current_traceparent()
        self._connection.execute(
            insert(outbox_events).values(
                id=event_id,
                tenant_id=self._tenant_id,
                workspace_id=workspace_id,
                event_type=action,
                aggregate_type=object_type,
                aggregate_id=object_id,
                payload={
                    "object_id": str(object_id),
                    "project_id": str(project_id) if project_id else None,
                    "actor_id": str(actor_id) if actor_id else None,
                    "data": dict(after) if after is not None else {},
                    **({TRACEPARENT: traceparent} if traceparent is not None else {}),
                },
                created_by=actor_id,
            )
        )
        return event_id


class PostgresUnitOfWork:
    def __init__(self, connection: Connection, tenant_id: UUID) -> None:
        self._analysis = PostgresAnalysisRepository(connection)
        self._identity = PostgresIdentityRepository(connection)
        self._library = PostgresLibraryRepository(connection)
        self._claims = PostgresClaimRepository(connection)
        self._ingestion = PostgresIngestionRepository(connection)
        self._extraction = PostgresExtractionRepository(connection)
        self._retrieval = PostgresRetrievalRepository(connection)
        self._graph = PostgresGraphRepository(connection)
        self._graphrag = PostgresGraphRagRepository(connection)
        self._overview = PostgresOverviewRepository(connection)
        self._ai = PostgresAiSettingsRepository(connection)
        self._lifecycle = PostgresLifecycleRepository(connection, tenant_id)
        self._access = PostgresAccessRepository(connection, tenant_id)
        self._activity = PostgresActivityLog(connection, tenant_id)

    @property
    def analysis(self) -> PostgresAnalysisRepository:
        return self._analysis

    @property
    def identity(self) -> PostgresIdentityRepository:
        return self._identity

    @property
    def library(self) -> PostgresLibraryRepository:
        return self._library

    @property
    def claims(self) -> PostgresClaimRepository:
        return self._claims

    @property
    def ingestion(self) -> PostgresIngestionRepository:
        return self._ingestion

    @property
    def extraction(self) -> PostgresExtractionRepository:
        return self._extraction

    @property
    def retrieval(self) -> PostgresRetrievalRepository:
        return self._retrieval

    @property
    def graph(self) -> PostgresGraphRepository:
        return self._graph

    @property
    def graphrag(self) -> PostgresGraphRagRepository:
        return self._graphrag

    @property
    def overview(self) -> PostgresOverviewRepository:
        return self._overview

    @property
    def ai(self) -> PostgresAiSettingsRepository:
        return self._ai

    @property
    def lifecycle(self) -> PostgresLifecycleRepository:
        return self._lifecycle

    @property
    def access(self) -> PostgresAccessRepository:
        return self._access

    @property
    def activity(self) -> PostgresActivityLog:
        return self._activity


class PostgresUnitOfWorkFactory:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    @contextmanager
    def begin(self, tenant_id: UUID) -> Iterator[PostgresUnitOfWork]:
        try:
            with self._engine.begin() as connection:
                connection.execute(_SET_TENANT, {"tenant_id": str(tenant_id)})
                yield PostgresUnitOfWork(connection, tenant_id)
        except (DBAPIError, PoolTimeoutError) as error:
            # Deferred invariant checks run at commit, so this also covers the commit itself.
            translated = translate(error) if isinstance(error, DBAPIError) else None
            if translated is None:
                with outages_reported():
                    raise
            raise translated from error


class PostgresPrincipalDirectory:
    """Finds the user behind a verified identity and loads the roles they hold."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def resolve(self, issuer: str, subject: str) -> Principal | None:
        with outages_reported(), self._engine.begin() as connection:
            identity = connection.execute(
                text(
                    "SELECT user_id, tenant_id, user_status, tenant_status, sessions_valid_from "
                    "FROM resolve_principal(:issuer, :subject)"
                ),
                {"issuer": issuer, "subject": subject},
            ).one_or_none()
            if identity is None:
                return None
            active = RecordStatus.ACTIVE.value
            if identity.user_status != active or identity.tenant_status != active:
                return None

            connection.execute(_SET_TENANT, {"tenant_id": str(identity.tenant_id)})
            display_name = connection.execute(
                select(users.c.display_name).where(users.c.id == identity.user_id)
            ).scalar_one()
            roles = connection.execute(
                select(memberships.c.organization_id, memberships.c.role).where(
                    memberships.c.user_id == identity.user_id
                )
            )
            return Principal(
                user_id=identity.user_id,
                tenant_id=identity.tenant_id,
                display_name=display_name,
                roles={row.organization_id: Role(row.role) for row in roles},
                sessions_valid_from=identity.sessions_valid_from,
            )


class PostgresApiTokenDirectory:
    """Finds the API token behind a lookup id, and who a program with it is (ADR-035)."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def find(self, lookup_id: str) -> StoredToken | None:
        with outages_reported(), self._engine.begin() as connection:
            row = connection.execute(
                text("SELECT * FROM resolve_api_token(:lookup_id)"), {"lookup_id": lookup_id}
            ).one_or_none()
        if row is None:
            return None
        principal = None
        if row.role is not None:
            principal = Principal(
                user_id=row.user_id,
                tenant_id=row.tenant_id,
                display_name=row.display_name,
                # The token is for this organization, whatever else its person belongs to.
                roles={row.organization_id: Role(row.role)},
                token=TokenGrant(
                    token_id=row.token_id,
                    scopes=frozenset(Permission(scope) for scope in row.scopes),
                    workspace_id=row.workspace_id,
                ),
            )
        return StoredToken(
            id=row.token_id,
            tenant_id=row.tenant_id,
            principal=principal,
            refusal=TokenRefusal(row.refusal) if row.refusal is not None else None,
            digest=row.secret_hash,
            previous_digest=row.previous_secret_hash,
            previous_valid=row.previous_valid,
            use_is_noted=row.use_is_noted,
        )
