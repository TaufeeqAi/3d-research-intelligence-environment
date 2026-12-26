"""Every route of the API called by a program (ADR-035).

The token belongs to an organization administrator and has every scope a token can have, so what
is refused here is refused to every token. The routes come from ``declared.py``: a new one that
needs a permission no token can hold must refuse the token, and one that is only for people for
another reason has to be listed there in ``PEOPLE_ONLY``.
"""

from collections.abc import Mapping
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from app.domain.identity.policy import TOKEN_PERMISSIONS, Permission
from app.domain.vocabulary import Role
from tests.integration.access_lab import bearer
from tests.integration.conftest import Api
from tests.integration.isolation.declared import OPERATIONS, PEOPLE_ONLY
from tests.integration.isolation.routes import requests_for
from tests.integration.isolation.world import World


class Program(Api):
    """A caller that sends a token and nothing else."""

    def __init__(self, client: TestClient, token: str) -> None:
        super().__init__(client, "a program")
        self._headers = bearer(token)


def _program(client: TestClient, world: World, scopes: set[Permission], **fields: str) -> Program:
    body = {
        "organization_id": world.ids["organization"],
        "name": "Planted",
        "scopes": sorted(scopes),
        "expires_in_days": 1,
        **fields,
    }
    return Program(client, world.person(Role.ORG_ADMIN).post("/api-tokens", body)["secret"])


@pytest.fixture(scope="module")
def program(client: TestClient, worlds: Mapping[str, World]) -> Program:
    return _program(client, worlds["sister"], set(TOKEN_PERMISSIONS))


@pytest.fixture(scope="module")
def reader(client: TestClient, worlds: Mapping[str, World]) -> Program:
    return _program(client, worlds["sister"], {Permission.READ})


@pytest.fixture(scope="module")
def visitor(client: TestClient, worlds: Mapping[str, World]) -> Program:
    """A token for the workspace next door, made by the administrator of both."""
    scopes = set(TOKEN_PERMISSIONS)
    return _program(
        client, worlds["alpha"], scopes, workspace_id=worlds["neighbour"].ids["workspace"]
    )


def _ids(world: World, *, reads: bool) -> dict[str, str]:
    """Real identifiers to read with. Otherwise only the workspace and the organization are
    real, so nothing is changed by a request that is let through."""
    return {
        name: value if reads or name in ("workspace", "organization") else str(uuid4())
        for name, value in world.ids.items()
    }


def _for_people(operation: str) -> bool:
    permission = OPERATIONS[operation].permission
    return operation in PEOPLE_ONLY or (
        permission is not None and permission not in TOKEN_PERMISSIONS
    )


def _reads(operation: str) -> bool:
    """What a token with nothing but the reading scope may do."""
    reading = OPERATIONS[operation].permission in (None, Permission.READ)
    return reading and operation not in PEOPLE_ONLY


@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_program_gets_through_only_where_programs_may(
    client: TestClient, worlds: Mapping[str, World], program: Program, operation: str
) -> None:
    for request in requests_for(client.app, operation):  # type: ignore[arg-type]
        ids = _ids(worlds["sister"], reads=request.reads)
        response = request.send(client, program, ids)
        if _for_people(operation):
            assert response.status_code == 403, response.text
            assert response.json()["code"] == "permission_denied"
        elif request.reads:
            assert response.status_code == 200, response.text
        else:
            assert response.status_code in (200, 201, 202, 204, 404, 409, 422), response.text


@pytest.mark.parametrize("operation", [name for name in OPERATIONS if not _reads(name)])
def test_a_reading_scope_changes_nothing(
    client: TestClient, worlds: Mapping[str, World], reader: Program, operation: str
) -> None:
    for request in requests_for(client.app, operation):  # type: ignore[arg-type]
        response = request.send(client, reader, _ids(worlds["sister"], reads=request.reads))
        assert response.status_code == 403, response.text


@pytest.mark.parametrize("operation", [name for name in OPERATIONS if not _for_people(name)])
def test_a_token_for_the_workspace_next_door_finds_nothing_here(
    client: TestClient, worlds: Mapping[str, World], visitor: Program, operation: str
) -> None:
    """Its person may enter both workspaces. The answer is the one for a workspace that does
    not exist."""
    alpha = worlds["alpha"]
    for request in requests_for(client.app, operation):  # type: ignore[arg-type]
        response = request.send(client, visitor, alpha.ids)
        if "path.workspace_id" in request.places():
            assert response.status_code == 404, response.text
            assert response.json()["detail"] == f"workspace {alpha.ids['workspace']} was not found"
        else:
            assert response.status_code == 200, response.text
            assert alpha.ids["workspace"] not in response.text


def test_what_is_declared_for_people_is_all_there_is() -> None:
    assert set(OPERATIONS) >= PEOPLE_ONLY
    everything_else = {name for name in OPERATIONS if not _for_people(name)}
    # The largest group of routes stays open to programs; this is no list to keep, but it shows
    # that the tests above did not pass because everything was refused.
    assert len(everything_else) > 60
