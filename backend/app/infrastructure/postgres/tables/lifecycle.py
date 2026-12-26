"""Exports of research data and requests to delete it (ADR-031).

A deletion request is also the record that the deletion happened. It must therefore outlive what
it removes, so it holds identifiers and counts only, never a name or any content, and no foreign
key ties it to the tenant, the workspace, the project or the person it names.
"""

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Column,
    DateTime,
    Index,
    Integer,
    Table,
    Text,
    Uuid,
    text,
)

from app.domain.vocabulary import (
    DeletionKind,
    DeletionOrigin,
    DeletionState,
    DeletionStep,
    ExportState,
    RecordStatus,
)
from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.schema import (
    TABLE_SCOPES,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    sha256_column,
    timestamp,
)

_ACTIVE_DELETION = "state IN ('pending', 'running')"
_UNFINISHED_EXPORT = "state IN ('requested', 'running')"

deletion_requests = Table(
    "deletion_requests",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=text("uuidv7()")),
    Column("tenant_id", Uuid, nullable=False),
    Column("organization_id", Uuid),
    Column("workspace_id", Uuid),
    Column("project_id", Uuid),
    *enum_column("kind", DeletionKind),  # type: ignore[arg-type]
    *enum_column("origin", DeletionOrigin, default=DeletionOrigin.USER),  # type: ignore[arg-type]
    *enum_column("state", DeletionState, default=DeletionState.PENDING),  # type: ignore[arg-type]
    *enum_column("step", DeletionStep, default=DeletionStep.STOP),  # type: ignore[arg-type]
    Column("requested_by", Uuid),
    Column("requested_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    # The grace period ends here; nothing is removed earlier.
    Column("execute_after", DateTime(timezone=True), nullable=False),
    # The status the target had before, restored when the request is cancelled.
    *enum_column("previous_status", RecordStatus),  # type: ignore[arg-type]
    Column("cancelled_by", Uuid),
    timestamp("cancelled_at"),
    timestamp("started_at"),
    timestamp("finished_at"),
    # What was removed: a number per kind of record, file and index entry.
    jsonb("counts", default="{}"),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    Column("last_error", Text),
    Column("available_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("lease_owner", Text),
    timestamp("lease_expires_at"),
    # When the outcome was last written to the ledger kept outside this database.
    timestamp("ledger_at"),
    CheckConstraint(
        "(kind = 'tenant' AND workspace_id IS NULL AND project_id IS NULL)"
        " OR (kind = 'workspace' AND workspace_id IS NOT NULL AND project_id IS NULL)"
        " OR (kind = 'project' AND workspace_id IS NOT NULL AND project_id IS NOT NULL)",
        name="target_matches_kind",
    ),
    CheckConstraint("(origin = 'user') = (requested_by IS NOT NULL)", name="user_request_has_user"),
    CheckConstraint("execute_after >= requested_at", name="grace_not_negative"),
    CheckConstraint("(lease_owner IS NULL) = (lease_expires_at IS NULL)", name="lease_complete"),
    CheckConstraint(
        "(state = 'cancelled') = (cancelled_at IS NOT NULL)", name="cancelled_has_time"
    ),
    CheckConstraint("(state = 'completed') = (finished_at IS NOT NULL)", name="completed_has_time"),
    CheckConstraint("attempts >= 0", name="attempts_not_negative"),
    # One open request per target.
    Index(
        "uq_deletion_requests_active_target",
        "tenant_id",
        "kind",
        text("COALESCE(project_id, workspace_id, tenant_id)"),
        unique=True,
        postgresql_where=text(_ACTIVE_DELETION),
    ),
    Index(
        "ix_deletion_requests_open",
        "available_at",
        postgresql_where=text(f"{_ACTIVE_DELETION} OR ledger_at IS NULL"),
    ),
    Index("ix_deletion_requests_workspace_id", "workspace_id"),
)
TABLE_SCOPES["deletion_requests"] = Scope.TENANT

data_exports = define(
    "data_exports",
    Scope.WORKSPACE,
    # An export of one project, or of the whole workspace when it is null.
    ref("project_id", "projects", nullable=True),
    enum_column("state", ExportState, default=ExportState.REQUESTED),
    # What the archive holds: a number per kind of record, and the original files.
    jsonb("counts", default="{}"),
    Column("missing_files", Integer, nullable=False, server_default=text("0")),
    sha256_column("sha256", nullable=True),
    Column("size_bytes", BigInteger),
    Column("error", Text),
    Column("attempts", Integer, nullable=False, server_default=text("0")),
    timestamp("available_at", nullable=False),
    Column("lease_owner", Text),
    timestamp("lease_expires_at"),
    timestamp("finished_at"),
    timestamp("expires_at"),
    CheckConstraint("(lease_owner IS NULL) = (lease_expires_at IS NULL)", name="lease_complete"),
    CheckConstraint(
        "state <> 'ready' OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL "
        "AND finished_at IS NOT NULL AND expires_at IS NOT NULL)",
        name="ready_is_complete",
    ),
    CheckConstraint("(state = 'failed') = (error IS NOT NULL)", name="failed_has_error"),
    CheckConstraint("missing_files >= 0 AND attempts >= 0", name="numbers_not_negative"),
    # One export at a time per project or workspace.
    Index(
        "uq_data_exports_unfinished",
        "tenant_id",
        "workspace_id",
        text("COALESCE(project_id, workspace_id)"),
        unique=True,
        postgresql_where=text(_UNFINISHED_EXPORT),
    ),
    Index(
        "ix_data_exports_open",
        "available_at",
        postgresql_where=text("state IN ('requested', 'running', 'ready')"),
    ),
    mutable=True,
)
