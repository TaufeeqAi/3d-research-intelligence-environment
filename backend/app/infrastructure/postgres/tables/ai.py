"""Provider keys and the model each task uses (ADR-027).

A key is stored only sealed: the ciphertext of the key, the nonce, and the data key wrapped by a
master key that lives outside the database. A credential without a key (a local endpoint) has
none of the four, and a credential never has some of them without the others.
"""

from sqlalchemy import (
    CheckConstraint,
    Column,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Text,
    Uuid,
    text,
)

from app.domain.ai.models import ChoiceKind, CredentialStatus, ModelTask, ProviderId
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    enum_column,
    ref,
    timestamp,
    uq,
)

provider_credentials = define(
    "provider_credentials",
    Scope.TENANT,
    ref("organization_id", "organizations", Scope.TENANT),
    enum_column("provider", ProviderId),
    Column("label", Text, nullable=False),
    Column("base_url", Text),
    Column("key_hint", Text),
    Column("ciphertext", LargeBinary),
    Column("nonce", LargeBinary),
    Column("wrapped_key", LargeBinary),
    Column("master_key_id", Text),
    CheckConstraint(
        "num_nulls(ciphertext, nonce, wrapped_key, master_key_id) IN (0, 4)",
        name="sealed_key_complete",
    ),
    enum_column("status", CredentialStatus, default=CredentialStatus.ACTIVE),
    # Raised when the key or the endpoint changes, so cached clients are rebuilt.
    Column("key_version", Integer, nullable=False, server_default=text("1")),
    timestamp("checked_at"),
    Column("check_error", Text),
    uq("tenant_id", "organization_id", "label", key="organization_label"),
    uq("tenant_id", "organization_id", "id", key="organization_scope"),
    mutable=True,
)

# One row per task and scope: the organization's choice (workspace_id NULL) or a workspace's.
# A change replaces the row, so created_at and created_by say who chose it and when.
task_model_assignments = define(
    "task_model_assignments",
    Scope.TENANT,
    ref("organization_id", "organizations", Scope.TENANT),
    ref("workspace_id", "workspaces", Scope.TENANT, nullable=True),
    enum_column("task", ModelTask),
    enum_column("kind", ChoiceKind),
    Column("credential_id", Uuid),
    # The credential must belong to the same organization as the choice.
    ForeignKeyConstraint(
        ["tenant_id", "organization_id", "credential_id"],
        [
            "provider_credentials.tenant_id",
            "provider_credentials.organization_id",
            "provider_credentials.id",
        ],
        name="fk_task_model_assignments_credential_id",
    ),
    Index("ix_task_model_assignments_credential_id", "credential_id"),
    Column("model", Text),
    Column("max_output_tokens", Integer),
    CheckConstraint(
        "(kind = 'model' AND credential_id IS NOT NULL AND model IS NOT NULL)"
        " OR (kind <> 'model' AND credential_id IS NULL AND model IS NULL)",
        name="model_choice_complete",
    ),
    CheckConstraint(
        "max_output_tokens IS NULL OR max_output_tokens BETWEEN 256 AND 200000",
        name="max_output_tokens_range",
    ),
    Index(
        "uq_task_model_assignments_organization",
        "tenant_id",
        "organization_id",
        "task",
        unique=True,
        postgresql_where=text("workspace_id IS NULL"),
    ),
    Index(
        "uq_task_model_assignments_workspace",
        "tenant_id",
        "workspace_id",
        "task",
        unique=True,
        postgresql_where=text("workspace_id IS NOT NULL"),
    ),
)
