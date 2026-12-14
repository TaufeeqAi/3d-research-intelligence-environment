"""Role-based access rules (Security and Data Governance, SEC-ID).

Roles are held per organization. A workspace belongs to one organization, so the role a caller
holds there decides what they may do in the workspace and its projects. Project-level overrides
(``project_members``) and explicit grants (``access_policies``) are stored but not evaluated yet.
"""

from enum import StrEnum
from uuid import UUID

from app.domain.common.errors import PermissionDeniedError
from app.domain.identity.models import Principal
from app.domain.vocabulary import Role


class Permission(StrEnum):
    READ = "read"
    MANAGE_WORKSPACES = "manage_workspaces"
    MANAGE_PROJECTS = "manage_projects"
    WRITE_LIBRARY = "write_library"
    WRITE_CLAIMS = "write_claims"
    REVIEW = "review"
    # Store, replace and remove provider keys, and choose the organization's models.
    MANAGE_AI_PROVIDERS = "manage_ai_providers"


_ALL = frozenset(Permission)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ORG_ADMIN: _ALL,
    Role.WORKSPACE_OWNER: _ALL - {Permission.MANAGE_AI_PROVIDERS},
    Role.RESEARCHER: frozenset(
        {
            Permission.READ,
            Permission.MANAGE_PROJECTS,
            Permission.WRITE_LIBRARY,
            Permission.WRITE_CLAIMS,
        }
    ),
    Role.REVIEWER: frozenset({Permission.READ, Permission.REVIEW}),
    Role.VIEWER: frozenset({Permission.READ}),
    # Operates the platform; has no access to research content through the product API.
    Role.SYSTEM_OPERATOR: frozenset(),
}


def is_allowed(principal: Principal, organization_id: UUID, permission: Permission) -> bool:
    role = principal.role_in(organization_id)
    return role is not None and permission in ROLE_PERMISSIONS[role]


def authorize(principal: Principal, organization_id: UUID, permission: Permission) -> None:
    if not is_allowed(principal, organization_id, permission):
        raise PermissionDeniedError(f"this action requires the '{permission.value}' permission")
