"""Identity and organization tables (ontology §3.1)."""

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKeyConstraint,
    Table,
    Text,
    UniqueConstraint,
    Uuid,
    text,
)

from app.domain.vocabulary import RecordStatus, Role
from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    timestamp,
    uq,
    user_ref,
)

_STATUSES = ", ".join(f"'{status.value}'" for status in RecordStatus)

# The tenant is the isolation boundary itself, so it has no tenant_id column.
tenants = Table(
    "tenants",
    metadata,
    Column("id", Uuid, primary_key=True, server_default=text("uuidv7()")),
    Column("name", Text, nullable=False),
    Column("slug", Text, nullable=False),
    Column("status", Text, nullable=False, server_default=text("'active'")),
    Column("data_region", Text, nullable=False, server_default=text("'default'")),
    Column("created_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    Column("updated_at", DateTime(timezone=True), nullable=False, server_default=text("now()")),
    UniqueConstraint("slug", name="uq_tenants_slug"),
    CheckConstraint(f"status IN ({_STATUSES})", name="status_valid"),
    CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'", name="slug_format"),
)

organizations = define(
    "organizations",
    Scope.TENANT,
    Column("name", Text, nullable=False),
    uq("tenant_id", "name"),
)

users = define(
    "users",
    Scope.TENANT,
    Column("issuer", Text, nullable=False),
    Column("external_subject", Text, nullable=False),
    Column("display_name", Text, nullable=False),
    Column("email", Text),
    enum_column("status", RecordStatus, default=RecordStatus.ACTIVE),
    # Sessions that began earlier were ended (ADR-035). NULL: none ever were.
    timestamp("sessions_valid_from"),
    # One identity belongs to exactly one tenant in v1 (OQ-1: nothing is shared across tenants).
    uq("issuer", "external_subject"),
    mutable=True,
)

memberships = define(
    "memberships",
    Scope.TENANT,
    user_ref("user_id"),
    ref("organization_id", "organizations", Scope.TENANT),
    enum_column("role", Role),
    uq("tenant_id", "user_id", "organization_id", key="user_organization"),
)

workspaces = define(
    "workspaces",
    Scope.TENANT,
    ref("organization_id", "organizations", Scope.TENANT),
    Column("name", Text, nullable=False),
    enum_column("status", RecordStatus, default=RecordStatus.ACTIVE),
    uq("tenant_id", "organization_id", "name", key="organization_name"),
    mutable=True,
)

projects = define(
    "projects",
    Scope.WORKSPACE,
    Column("name", Text, nullable=False),
    Column("description", Text),
    Column("research_focus", Text),
    enum_column("status", RecordStatus, default=RecordStatus.ACTIVE),
    uq("tenant_id", "workspace_id", "name", key="workspace_name"),
    mutable=True,
)

project_members = define(
    "project_members",
    Scope.PROJECT,
    user_ref("user_id"),
    enum_column("role", Role),
    uq("project_id", "user_id"),
)

project_papers = define(
    "project_papers",
    Scope.PROJECT,
    ref("paper_id", "papers"),
    uq("project_id", "paper_id"),
)

access_policies = define(
    "access_policies",
    Scope.TENANT,
    ref("workspace_id", "workspaces", Scope.TENANT, nullable=True),
    Column("project_id", Uuid),
    ForeignKeyConstraint(
        ["tenant_id", "workspace_id", "project_id"],
        ["projects.tenant_id", "projects.workspace_id", "projects.id"],
        name="fk_access_policies_project_id",
    ),
    CheckConstraint("project_id IS NULL OR workspace_id IS NOT NULL", name="project_has_workspace"),
    user_ref("subject_user_id"),
    Column("permission", Text, nullable=False),
    jsonb("conditions", default="{}"),
)
