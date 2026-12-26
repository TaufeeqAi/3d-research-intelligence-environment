"""Tenants, people and the places where research is organized (ontology §3.1)."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import TYPE_CHECKING
from uuid import UUID

from app.domain.vocabulary import RecordStatus, Role

if TYPE_CHECKING:
    from app.domain.identity.policy import Permission


@dataclass(frozen=True, slots=True)
class TokenGrant:
    """The API token a program signed in with, and what it narrows its person's rights to
    (ADR-035)."""

    token_id: UUID
    scopes: frozenset[Permission]
    # None: every workspace of the token's organization.
    workspace_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class Principal:
    """The authenticated caller, built by the backend from a verified identity."""

    user_id: UUID
    tenant_id: UUID
    display_name: str
    # Role held in each organization of the tenant.
    roles: Mapping[UUID, Role]
    # How the caller signed in: None is the person, a grant is a program acting for them.
    token: TokenGrant | None = None
    # Sessions of this person that began earlier were ended (ADR-035).
    sessions_valid_from: datetime | None = None

    def role_in(self, organization_id: UUID) -> Role | None:
        return self.roles.get(organization_id)

    def may_enter(self, workspace_id: UUID) -> bool:
        """False for a program whose token is for another workspace."""
        return self.token is None or self.token.workspace_id in (None, workspace_id)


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
