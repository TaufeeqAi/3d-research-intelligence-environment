"""Operator tooling: create tenants and their first users.

These functions need a connection that owns the schema (the migration role). The application
role cannot create a tenant: row-level security only lets it see and write the tenant it is
currently working for. Provisioning is therefore a deliberate, audited operator action.
"""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Engine, insert, select

from app.domain.common.errors import ConflictError, NotFoundError
from app.domain.common.ids import new_id
from app.domain.vocabulary import ActorKind, Role
from app.infrastructure.postgres.tables.governance import audit_events
from app.infrastructure.postgres.tables.identity import (
    memberships,
    organizations,
    tenants,
    users,
)

DEV_ISSUER = "dev"


@dataclass(frozen=True, slots=True)
class ProvisionedTenant:
    tenant_id: UUID
    organization_id: UUID
    admin_user_id: UUID


def provision_tenant(
    engine: Engine,
    *,
    name: str,
    slug: str,
    organization_name: str,
    admin_subject: str,
    admin_display_name: str,
    admin_email: str | None = None,
    admin_issuer: str = DEV_ISSUER,
) -> ProvisionedTenant:
    """Create a tenant with one organization and one organization administrator."""
    tenant_id, organization_id = new_id(), new_id()
    with engine.begin() as connection:
        if connection.execute(select(tenants.c.id).where(tenants.c.slug == slug)).first():
            raise ConflictError(f"a tenant with the slug '{slug}' already exists")
        connection.execute(insert(tenants).values(id=tenant_id, name=name, slug=slug))
        connection.execute(
            insert(organizations).values(
                id=organization_id, tenant_id=tenant_id, name=organization_name
            )
        )
        connection.execute(
            insert(audit_events).values(
                id=new_id(),
                tenant_id=tenant_id,
                actor_kind=ActorKind.SYSTEM.value,
                action="tenant.provisioned",
                object_type="tenant",
                object_id=tenant_id,
                after_summary={"name": name, "slug": slug},
            )
        )
    admin_user_id = add_user(
        engine,
        tenant_id=tenant_id,
        organization_id=organization_id,
        subject=admin_subject,
        display_name=admin_display_name,
        role=Role.ORG_ADMIN,
        email=admin_email,
        issuer=admin_issuer,
    )
    return ProvisionedTenant(tenant_id, organization_id, admin_user_id)


def add_user(
    engine: Engine,
    *,
    tenant_id: UUID,
    organization_id: UUID,
    subject: str,
    display_name: str,
    role: Role,
    email: str | None = None,
    issuer: str = DEV_ISSUER,
) -> UUID:
    """Register an identity in a tenant and give it a role in one organization."""
    user_id = new_id()
    with engine.begin() as connection:
        organization = connection.execute(
            select(organizations.c.id).where(
                organizations.c.tenant_id == tenant_id, organizations.c.id == organization_id
            )
        ).first()
        if organization is None:
            raise NotFoundError("organization", organization_id)
        taken = connection.execute(
            select(users.c.id).where(users.c.issuer == issuer, users.c.external_subject == subject)
        ).first()
        if taken is not None:
            raise ConflictError(f"the identity '{subject}' is already registered")
        connection.execute(
            insert(users).values(
                id=user_id,
                tenant_id=tenant_id,
                issuer=issuer,
                external_subject=subject,
                display_name=display_name,
                email=email,
            )
        )
        connection.execute(
            insert(memberships).values(
                id=new_id(),
                tenant_id=tenant_id,
                user_id=user_id,
                organization_id=organization_id,
                role=role.value,
            )
        )
        connection.execute(
            insert(audit_events).values(
                id=new_id(),
                tenant_id=tenant_id,
                actor_kind=ActorKind.SYSTEM.value,
                action="user.registered",
                object_type="user",
                object_id=user_id,
                after_summary={"role": role.value, "organization_id": str(organization_id)},
            )
        )
    return user_id
