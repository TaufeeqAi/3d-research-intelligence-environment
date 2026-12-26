"""Every route of the API against callers who should get nothing from it.

The routes come from the running application and what each requires from ``declared.py``. A new
route without a declaration, or one that accepts an identifier no declared request carries,
fails the first two tests, so it cannot be added without being attacked here.

"Nothing" is tested in the strict sense: the answer to a request that names somebody else's
record must be the same, letter for letter, as the answer to one that names a record that does
not exist. A different status, message or count would tell the caller that it does.
"""

import re
from collections.abc import Mapping
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from sqlalchemy import Engine, insert

from app.domain.common.ids import new_id
from app.domain.identity.policy import ROLE_PERMISSIONS, Permission
from app.domain.vocabulary import Role
from app.infrastructure.postgres.tables.identity import memberships, users
from tests.integration.conftest import Api
from tests.integration.isolation.declared import OPERATIONS, PUBLIC, PUBLIC_PAGES
from tests.integration.isolation.routes import identifiers_accepted, requests_for, routes_of
from tests.integration.isolation.world import GROQ_KEY, World

# Records that the workspaces of one organization share, and its administrator's own token.
_OF_THE_ORGANIZATION = {"organization", "credential", "api_token", "person"}
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")

# How a route answers one identifier that does not exist when it is not "404: <it> was not
# found". Either as invalid input, with these words:
_INVALID = {
    ("registerPaperVersion", "body.supersedes_version_id"): "must be a version of the same paper",
    ("createEvidenceSpan", "body.section_id"): "a record that does not exist here",
    ("createEvidenceSpan", "body.table_id"): "a record that does not exist here",
    ("searchProject", "body.paper_ids"): "names a paper that is not in this project",
    ("askResearchQuestion", "body.paper_ids"): "names a paper that is not in this project",
}
# or, where the identifier is a filter, with what matches it: nothing.
_FILTERS = {
    ("describePaperVersions", "query.ids"),
    ("getGraphEdgeEvidence", "query.edge_id"),
    ("listClaims", "query.paper_version_id"),
    ("listCommunities", "query.parent_id"),
    ("listConflictAssessments", "query.side_id"),
    ("listExports", "query.project_id"),
    ("listIngestionJobs", "query.paper_version_id"),
}


def _names(world: World) -> dict[str, str]:
    """The identifiers of ``world`` that do not exist: same names, random values."""
    return {name: str(uuid4()) for name in world.ids}


def _anonymous(response: Response, ids: Mapping[str, str]) -> tuple[int, str]:
    """The answer with each identifier of the request replaced by its name."""
    text = response.text
    for name, identifier in ids.items():
        text = text.replace(identifier, f"<{name}>")
    return response.status_code, text


def _reveals(
    response: Response, world: World, *, sent: Mapping[str, str], caller: World | None = None
) -> set[str]:
    """What of ``world`` an answer contains beyond what the request itself named and what the
    caller shares with it: the tenant, or the organization and its keys."""
    known = set(sent.values())
    if caller is not None:
        known |= {str(caller.tenant_id), *(caller.ids[name] for name in _OF_THE_ORGANIZATION)}
        if caller.organization is world.organization:
            known |= {world.ids[name] for name in _OF_THE_ORGANIZATION}
    return {secret for secret in world.secrets() if secret in response.text} - known


# ---------------------------------------------------------------------------- the declaration
def test_every_route_declares_what_it_requires(client: TestClient) -> None:
    routes = routes_of(client.app)  # type: ignore[arg-type]
    pages = {route.path for route in routes if route.operation is None}
    assert pages == PUBLIC_PAGES
    operations = [route.operation for route in routes if route.operation]
    assert len(operations) == len(set(operations))
    assert set(operations) == PUBLIC | set(OPERATIONS)
    assert not PUBLIC & set(OPERATIONS)


def test_every_identifier_a_route_accepts_is_attacked(client: TestClient) -> None:
    accepted = identifiers_accepted(client.app.openapi())  # type: ignore[attr-defined]
    sent = {
        operation: {
            place
            for request in requests_for(client.app, operation)  # type: ignore[arg-type]
            for place in request.places()
        }
        for operation in OPERATIONS
    }
    assert {name: places for name, places in accepted.items() if name not in PUBLIC} == sent


# ----------------------------------------------------------------------------- no credentials
@pytest.mark.parametrize("operation", OPERATIONS)
def test_a_request_without_a_known_identity_is_refused(
    client: TestClient, alpha_world: World, operation: str
) -> None:
    stranger = Api(client, f"nobody-{uuid4()}")
    for request in requests_for(client.app, operation):  # type: ignore[arg-type]
        for person in (None, stranger):
            response = request.send(client, person, alpha_world.ids)
            assert response.status_code == 401, response.text
            assert response.json()["code"] == "unauthenticated"
            assert _reveals(response, alpha_world, sent={}) == set()


def test_public_routes_hold_nothing_of_a_tenant(
    client: TestClient, worlds: Mapping[str, World]
) -> None:
    for route in routes_of(client.app):  # type: ignore[arg-type]
        if route.operation in PUBLIC or route.path in PUBLIC_PAGES:
            response = client.get(route.path)
            assert response.status_code == 200, route.path
            for world in worlds.values():
                assert _reveals(response, world, sent={}) == set()


# ---------------------------------------------------------------------------------- outsiders
@pytest.fixture(scope="module")
def unaffiliated(client: TestClient, owner_engine: Engine, alpha_world: World) -> Api:
    """A person of alpha's tenant who has no role in any organization."""
    subject = f"unaffiliated-{uuid4()}"
    with owner_engine.begin() as connection:
        connection.execute(
            insert(users).values(
                id=new_id(),
                tenant_id=alpha_world.tenant_id,
                issuer="dev",
                external_subject=subject,
                display_name="Unaffiliated",
            )
        )
    return Api(client, subject)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_outsiders_with_real_identifiers_learn_nothing(
    client: TestClient, worlds: Mapping[str, World], unaffiliated: Api, operation: str
) -> None:
    """Every identifier is alpha's own. The callers: administrators and viewers of another
    tenant and of another organization of the same tenant, and a person without a role."""
    alpha, beta, sister = worlds["alpha"], worlds["beta"], worlds["sister"]
    outsiders = {
        "another tenant": (beta, beta.person(Role.ORG_ADMIN)),
        "another tenant, viewer": (beta, beta.person(Role.VIEWER)),
        "another organization": (sister, sister.person(Role.ORG_ADMIN)),
        "no organization": (sister, unaffiliated),
    }
    for request in requests_for(client.app, operation):  # type: ignore[arg-type]
        for who, (own, person) in outsiders.items():
            real = request.send(client, person, alpha.ids)
            ghosts = _names(alpha)
            none = request.send(client, person, ghosts)
            assert _anonymous(real, alpha.ids) == _anonymous(none, ghosts), who
            assert _reveals(real, alpha, sent=alpha.ids, caller=own) == set(), who
            if request.places():
                assert real.status_code in (403, 404), (who, real.text)


@pytest.mark.parametrize("operation", OPERATIONS)
def test_one_foreign_identifier_in_an_own_request_is_not_found(
    client: TestClient, worlds: Mapping[str, World], operation: str
) -> None:
    """The caller administers a complete workspace of their own, and everything in the request
    is theirs but one identifier, in the path, the query or the body."""
    alpha = worlds["alpha"]
    for name in ("beta", "sister", "neighbour"):
        own = worlds[name]
        admin = own.person(Role.ORG_ADMIN)
        for request in requests_for(client.app, operation):  # type: ignore[arg-type]
            for place, record in request.places().items():
                if name == "neighbour" and record in {"workspace", *_OF_THE_ORGANIZATION}:
                    continue  # the same administrator: these are theirs too
                foreign, ghost = alpha.ids[record], str(uuid4())
                real = request.send(client, admin, own.ids, {place: foreign})
                none = request.send(client, admin, own.ids, {place: ghost})
                where = f"{name}: {place}"
                assert _reveals(real, alpha, sent={"it": foreign}, caller=own) == set(), where
                answers = _anonymous(real, {"it": foreign}), _anonymous(none, {"it": ghost})
                if operation == "askResearchQuestionStreamed" and place == "body.paper_ids":
                    # The stream has started: each run has its own identifier, then the error.
                    status, text = answers[1]
                    assert (answers[0][0], _UUID.sub("<run>", answers[0][1])) == (
                        status,
                        _UUID.sub("<run>", text),
                    ), where
                    assert "event: error" in text, where
                    assert "names a paper that is not in this project" in text, where
                    continue
                assert answers[0] == answers[1], where
                # That the caller's request fails for this identifier and not for something
                # checked before it: the answer names it, or says what is wrong with it.
                if (operation, place) in _FILTERS:
                    assert none.status_code == 200, where
                    assert none.json()["items"] == [], where
                elif words := _INVALID.get((operation, place)):
                    assert none.status_code == 422, (where, none.text)
                    assert words in none.text, (where, none.text)
                elif place == "path.organization_id" or place == "body.organization_id":
                    assert none.status_code == 403, (where, none.text)
                else:
                    assert none.status_code == 404, (where, none.text)
                    assert ghost in none.text, (where, none.text)


@pytest.mark.parametrize("name", ["beta", "sister", "neighbour"])
def test_a_workspace_reads_completely_and_only_as_itself(
    client: TestClient, worlds: Mapping[str, World], name: str
) -> None:
    """Every reading route with the caller's own identifiers works, which shows the requests
    above are refused for the foreign identifier alone, and no list, search or export holds
    anything of another workspace."""
    own = worlds[name]
    for operation, declared in OPERATIONS.items():
        if declared.permission is Permission.READ:
            for request in requests_for(client.app, operation):  # type: ignore[arg-type]
                if not request.reads:
                    continue
                response = request.send(client, own.person(Role.VIEWER), own.ids)
                assert response.status_code == 200, (operation, response.text)
                for other in worlds.values():
                    if other is not own:
                        found = _reveals(response, other, sent={}, caller=own)
                        assert found == set(), operation


@pytest.mark.parametrize("name", ["beta", "sister", "neighbour"])
def test_searching_for_another_workspaces_words_finds_nothing(
    worlds: Mapping[str, World], name: str
) -> None:
    alpha, own = worlds["alpha"], worlds[name]
    viewer, term = own.person(Role.VIEWER), alpha.marker
    searches = [
        viewer.request("GET", f"{own.base}/entities?q={term}"),
        viewer.request("GET", f"{own.base}/graph/nodes?q={term}"),
        viewer.request("GET", f"{own.base}/graphrag/communities?q={term}"),
        viewer.request("POST", f"{own.project}/search", {"query": term}),
        viewer.request("POST", f"{own.project}/research-runs", {"question": f"What is {term}?"}),
        viewer.request(
            "POST", f"{own.project}/research-runs/stream", {"question": f"What is {term}?"}
        ),
    ]
    for response in searches:
        assert response.status_code in (200, 201), response.text
        # The question itself comes back; nothing else of alpha does.
        assert _reveals(response, alpha, sent={"asked": term}, caller=own) == set()


def test_who_am_i_and_my_workspaces_stop_at_my_organizations(
    worlds: Mapping[str, World], unaffiliated: Api
) -> None:
    def listed(person: Api) -> set[str]:
        return {item["id"] for item in person.get("/workspaces")["items"]}

    def organizations(person: Api) -> set[str]:
        return {role["organization_id"] for role in person.get("/me")["roles"]}

    alpha, neighbour = worlds["alpha"], worlds["neighbour"]
    assert {alpha.ids["workspace"], neighbour.ids["workspace"]} <= listed(alpha.person(Role.VIEWER))
    for name in ("beta", "sister"):
        own = worlds[name]
        workspaces = listed(own.person(Role.VIEWER))
        assert own.ids["workspace"] in workspaces
        assert not workspaces & {alpha.ids["workspace"], neighbour.ids["workspace"]}
        assert organizations(own.person(Role.VIEWER)) == {own.ids["organization"]}
    assert listed(unaffiliated) == set()
    assert organizations(unaffiliated) == set()


# -------------------------------------------------------------------------------------- roles
@pytest.mark.parametrize("operation", OPERATIONS)
def test_each_role_may_do_what_its_permissions_say_and_nothing_else(
    client: TestClient, worlds: Mapping[str, World], operation: str
) -> None:
    """Reading routes are asked with real identifiers and must answer. For the others only the
    workspace is real: a role that holds the permission gets past it to "not found", so nothing
    is changed, and one that does not is stopped before anything is looked up."""
    world, permission = worlds["sister"], OPERATIONS[operation].permission
    for role in Role:
        allowed = permission is None or permission in ROLE_PERMISSIONS[role]
        for request in requests_for(client.app, operation):  # type: ignore[arg-type]
            ids = {
                **({} if request.reads else _names(world)),
                **{
                    name: value
                    for name, value in world.ids.items()
                    if request.reads or name in ("workspace", "organization")
                },
            }
            response = request.send(client, world.person(role), ids)
            if not allowed:
                assert response.status_code == 403, (role, response.text)
                assert response.json()["code"] == "permission_denied"
                assert f"'{permission}'" in response.json()["detail"]
            elif request.reads:
                assert response.status_code == 200, (role, response.text)
            else:
                assert response.status_code in (200, 201, 202, 204, 404, 409, 422), (
                    role,
                    response.text,
                )


def test_a_system_operator_reads_no_research(worlds: Mapping[str, World]) -> None:
    operator = worlds["sister"].person(Role.SYSTEM_OPERATOR)
    assert ROLE_PERMISSIONS[Role.SYSTEM_OPERATOR] == frozenset()
    assert operator.get("/workspaces")["items"] == []


def test_a_role_in_one_organization_is_worth_nothing_in_another(
    client: TestClient, worlds: Mapping[str, World], owner_engine: Engine
) -> None:
    """An administrator of one organization who is a viewer in another acts there as a viewer."""
    alpha, sister = worlds["alpha"], worlds["sister"]
    subject = f"both-{uuid4()}"
    person_id = new_id()
    with owner_engine.begin() as connection:
        connection.execute(
            insert(users).values(
                id=person_id,
                tenant_id=alpha.tenant_id,
                issuer="dev",
                external_subject=subject,
                display_name="Both",
            )
        )
        for organization, role in ((sister, Role.ORG_ADMIN), (alpha, Role.VIEWER)):
            connection.execute(
                insert(memberships).values(
                    id=new_id(),
                    tenant_id=alpha.tenant_id,
                    user_id=person_id,
                    organization_id=organization.organization.id,
                    role=role.value,
                )
            )
    person = Api(client, subject)
    paper = {"title": "Planted"}
    assert person.request("POST", f"{sister.base}/papers", paper).status_code == 201
    assert person.request("GET", f"{alpha.base}/papers").status_code == 200
    assert person.request("POST", f"{alpha.base}/papers", paper).status_code == 403
    keys = f"/organizations/{alpha.ids['organization']}/ai/credentials"
    body = {"provider": "groq", "label": "x", "api_key": GROQ_KEY}
    assert person.request("POST", keys, body).status_code == 403


def test_the_streamed_answer_is_refused_before_it_starts(worlds: Mapping[str, World]) -> None:
    """A stream begins with status 200, so whatever is refused later could only be said inside
    it. The workspace and the project are checked first."""
    alpha = worlds["alpha"]
    response = (
        worlds["beta"]
        .person(Role.ORG_ADMIN)
        .request("POST", f"{alpha.project}/research-runs/stream", {"question": "What is known?"})
    )
    assert response.status_code == 404
    assert response.headers["content-type"].startswith("application/problem+json")
    assert alpha.ids["workspace"] in response.json()["detail"]
