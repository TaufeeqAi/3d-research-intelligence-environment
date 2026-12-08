"""Tenants, people and the places where research is organized (ontology §3.1)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.domain.vocabulary import RecordStatus, Role


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller, built by the backend from a verified identity."""

    user_id: UUID
    tenant_id: UUID
    display_name: str
    # Role held in each organization of the tenant.
    roles: Mapping[UUID, Role]

    def role_in(self, organization_id: UUID) -> Role | None:
        return self.roles.get(organization_id)


@dataclass(frozen=True, slots=True)
class Workspace:
    id: UUID
    tenant_id: UUID
    organization_id: UUID
    name: str
    status: RecordStatus
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class Project:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    research_focus: str | None
    status: RecordStatus
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class ProjectPaper:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    paper_id: UUID
    created_at: datetime
    created_by: UUID | None
