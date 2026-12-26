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
    # Export a project, and delete it (ADR-031).
    EXPORT_AND_DELETE_PROJECTS = "export_and_delete_projects"
    # Export a whole workspace, and delete it with its papers and files.
    EXPORT_AND_DELETE_WORKSPACES = "export_and_delete_workspaces"
    # See and revoke every API token of the organization, turn tokens off, and end the sessions
    # of its people (ADR-035).
    MANAGE_ACCESS = "manage_access"


_ALL = frozenset(Permission)

ROLE_PERMISSIONS: dict[Role, frozenset[Permission]] = {
    Role.ORG_ADMIN: _ALL,
    # An owner runs the projects of a workspace from beginning to end. The workspace itself, with
    # the papers every project shares, is the organization's to take away.
    Role.WORKSPACE_OWNER: _ALL
    - {
        Permission.MANAGE_AI_PROVIDERS,
        Permission.EXPORT_AND_DELETE_WORKSPACES,
        Permission.MANAGE_ACCESS,
    },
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

# Everything an API token can ever be given (ADR-035). It is a list of what is allowed, so a
# permission that is added later is closed to programs until somebody adds it here. Left out:
#
# * access itself, provider keys, export and deletion: a stolen token must not be able to make
#   itself permanent, spend or redirect the organization's keys, or take or destroy everything;
# * workspaces, whose managers choose which model reads the papers;
# * reviews: "human verified" has to mean that a person looked (Evidence Policy).
#
# Whole groups of routes are closed to programs with ``require_person``, also where reading them
# needs no more than READ.
TOKEN_PERMISSIONS = frozenset(
    {
        Permission.READ,
        Permission.MANAGE_PROJECTS,
        Permission.WRITE_LIBRARY,
        Permission.WRITE_CLAIMS,
    }
)


def permissions_in(principal: Principal, organization_id: UUID) -> frozenset[Permission]:
    """What the caller may do in an organization: what their role allows today, and for a program
    only the part its token was given."""
    role = principal.role_in(organization_id)
    held = ROLE_PERMISSIONS[role] if role is not None else frozenset[Permission]()
    if principal.token is not None:
        held &= principal.token.scopes & TOKEN_PERMISSIONS
    return held


def is_allowed(principal: Principal, organization_id: UUID, permission: Permission) -> bool:
    return permission in permissions_in(principal, organization_id)


def require_person(principal: Principal) -> None:
    """Refuse a program, whatever its token and the role of its person allow."""
    if principal.token is not None:
        raise PermissionDeniedError("an API token cannot be used for this; sign in as a person")


def authorize(principal: Principal, organization_id: UUID, permission: Permission) -> None:
    if not is_allowed(principal, organization_id, permission):
        raise PermissionDeniedError(f"this action requires the '{permission.value}' permission")
