from uuid import uuid4

import pytest

from app.domain.common.errors import PermissionDeniedError
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission, authorize, is_allowed
from app.domain.vocabulary import Role

ORGANIZATION = uuid4()


def principal(role: Role) -> Principal:
    return Principal(uuid4(), uuid4(), "Test User", {ORGANIZATION: role})


@pytest.mark.parametrize(
    ("role", "allowed"),
    [
        (Role.ORG_ADMIN, set(Permission)),
        # Provider keys belong to the organization, so only its administrators store them, and a
        # workspace with its shared papers is theirs to export and delete (ADR-031). So is who has
        # access: everybody's API tokens and sessions (ADR-035).
        (
            Role.WORKSPACE_OWNER,
            set(Permission)
            - {
                Permission.MANAGE_AI_PROVIDERS,
                Permission.EXPORT_AND_DELETE_WORKSPACES,
                Permission.MANAGE_ACCESS,
            },
        ),
        (
            Role.RESEARCHER,
            {
                Permission.READ,
                Permission.MANAGE_PROJECTS,
                Permission.WRITE_LIBRARY,
                Permission.WRITE_CLAIMS,
            },
        ),
        (Role.REVIEWER, {Permission.READ, Permission.REVIEW}),
        (Role.VIEWER, {Permission.READ}),
        (Role.SYSTEM_OPERATOR, set()),
    ],
)
def test_each_role_has_exactly_its_permissions(role: Role, allowed: set[Permission]) -> None:
    granted = {p for p in Permission if is_allowed(principal(role), ORGANIZATION, p)}
    assert granted == allowed


def test_a_role_in_one_organization_gives_nothing_in_another() -> None:
    assert not is_allowed(principal(Role.ORG_ADMIN), uuid4(), Permission.READ)


def test_authorize_raises_for_a_missing_permission() -> None:
    with pytest.raises(PermissionDeniedError, match="review"):
        authorize(principal(Role.RESEARCHER), ORGANIZATION, Permission.REVIEW)
