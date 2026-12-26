"""Workspaces with one of everything, for the tests that try to cross a boundary.

Four are built once per run. ``alpha`` is the one under attack. The others hold the same kinds
of records, so an attacker's request is valid in every respect but the one identifier that
belongs to ``alpha``:

* ``neighbour`` is another workspace of the same organization;
* ``sister`` belongs to another organization of the same tenant;
* ``beta`` belongs to another tenant.

Each keeps the identifiers of its records by name, and a marker that appears in everything a
person typed into it.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from uuid import UUID, uuid4

from fastapi.testclient import TestClient
from sqlalchemy import Engine, insert

from app.domain.common.ids import new_id
from app.domain.vocabulary import Role
from app.infrastructure.postgres.provisioning import add_user, provision_tenant
from app.infrastructure.postgres.tables.identity import organizations
from tests.integration.conftest import Api
from tests.support.pdf import citing_papers, intelligence_papers

PAPERS = ("worldsim", "bair_a", "bair_b", "pushsim", "terranav")
QUESTION = "What FVD does WorldSim reach on Kinetics-600?"
GROQ_KEY = "gsk_test_" + "x" * 30 + "Ab12"


@dataclass(frozen=True)
class Organization:
    """An organization with one person per role."""

    tenant_id: UUID
    id: UUID
    people: Mapping[Role, Api]

    @property
    def admin(self) -> Api:
        return self.people[Role.ORG_ADMIN]


@dataclass
class World:
    """One workspace, its people, and the identifiers of one record of every kind."""

    name: str
    marker: str
    organization: Organization
    ids: dict[str, str] = field(default_factory=dict)

    @property
    def tenant_id(self) -> UUID:
        return self.organization.tenant_id

    @property
    def workspace_id(self) -> UUID:
        return UUID(self.ids["workspace"])

    @property
    def base(self) -> str:
        return f"/workspaces/{self.ids['workspace']}"

    @property
    def project(self) -> str:
        return f"{self.base}/projects/{self.ids['project']}"

    def person(self, role: Role) -> Api:
        return self.organization.people[role]

    def secrets(self) -> set[str]:
        """What no answer to an outsider may contain."""
        return {self.marker, *self.ids.values(), str(self.tenant_id)}


def new_organization(
    client: TestClient, owner_engine: Engine, name: str, tenant_id: UUID | None = None
) -> Organization:
    """A tenant with one organization, or a further organization of ``tenant_id``."""
    slug = f"{name}-{uuid4().hex[:10]}"
    if tenant_id is None:
        created = provision_tenant(
            owner_engine,
            name=name,
            slug=slug,
            organization_name=name,
            admin_subject=f"{slug}-{Role.ORG_ADMIN}",
            admin_display_name=name,
        )
        tenant_id, organization_id = created.tenant_id, created.organization_id
        missing = [role for role in Role if role is not Role.ORG_ADMIN]
    else:
        organization_id, missing = new_id(), list(Role)
        with owner_engine.begin() as connection:
            connection.execute(
                insert(organizations).values(id=organization_id, tenant_id=tenant_id, name=name)
            )
    for role in missing:
        add_user(
            owner_engine,
            tenant_id=tenant_id,
            organization_id=organization_id,
            subject=f"{slug}-{role}",
            display_name=f"{name} {role}",
            role=role,
        )
    people = {role: Api(client, f"{slug}-{role}") for role in Role}
    return Organization(tenant_id, organization_id, people)


def build_worlds(
    organizations_by_name: Mapping[str, Organization], drain: Callable[[], None]
) -> dict[str, World]:
    """Fill one workspace per entry. The worker runs for all of them together."""
    worlds: dict[str, World] = {}
    for name, organization in organizations_by_name.items():
        world = World(name, f"only-in-{name}-{uuid4().hex[:8]}", organization)
        worlds[name] = world
        _open(world)
    drain()
    for world in worlds.values():
        _library(world)
        _analysis(world)
    drain()
    for world in worlds.values():
        _community(world)
        _lifecycle(world)
        _access(world)
    drain()
    return worlds


def _open(world: World) -> None:
    ids, organization = world.ids, world.organization
    workspace = organization.admin.post(
        "/workspaces", {"organization_id": str(organization.id), "name": world.marker}
    )
    ids.update(organization=str(organization.id), workspace=workspace["id"])
    researcher = world.person(Role.RESEARCHER)
    project = researcher.post(
        f"{world.base}/projects", {"name": f"Project {world.marker}", "research_focus": "Video"}
    )
    ids["project"] = project["id"]
    papers = {**intelligence_papers(), **citing_papers()}
    for name in PAPERS:
        upload = researcher.upload(
            f"{world.base}/uploads", papers[name], title=f"{name} {world.marker}"
        )
        researcher.put(f"{world.project}/papers/{upload['paper_id']}")
        ids[f"paper:{name}"] = upload["paper_id"]
        ids[f"version:{name}"] = upload["version"]["id"]
        ids[f"job:{name}"] = upload["job"]["id"]
        ids[f"asset:{name}"] = upload["version"]["primary_asset"]["id"]
    for kind in ("paper", "version", "job", "asset"):
        ids[kind] = ids[f"{kind}:worldsim"]


def _library(world: World) -> None:
    ids, base = world.ids, world.base
    researcher, reviewer = world.person(Role.RESEARCHER), world.person(Role.REVIEWER)
    version = f"{base}/paper-versions/{ids['version']}"
    ids["parse_run"] = researcher.get(f"{version}/parse-runs")["items"][0]["id"]
    structure = researcher.get(f"{base}/parse-runs/{ids['parse_run']}/structure")
    ids["section"], ids["table"] = structure["sections"][0]["id"], structure["tables"][0]["id"]
    ids["extraction_run"] = researcher.get(f"{version}/extraction-runs")["items"][0]["id"]
    ids["span"] = researcher.post(
        f"{base}/parse-runs/{ids['parse_run']}/spans",
        {
            "span_kind": "text",
            "page_start": 1,
            "page_end": 1,
            "char_start": 0,
            "char_end": 8,
            "exact_text": world.marker,
        },
    )["id"]

    claim = researcher.post(
        f"{base}/claims",
        {
            "claim_type": "empirical_finding",
            "proposition": f"WorldSim improves FVD on BAIR Robot Pushing. {world.marker}",
            "epistemic_status": "measured",
            "paper_version_id": ids["version"],
            "evidence": [{"evidence_span_id": ids["span"]}],
        },
    )
    ids["claim"], ids["claim_link"] = claim["id"], claim["evidence"][0]["id"]
    corrected = researcher.post(
        f"{base}/claims",
        {
            "claim_type": "empirical_finding",
            "proposition": f"A first wording. {world.marker}",
            "epistemic_status": "human_asserted",
            "project_id": ids["project"],
        },
    )
    path = f"{base}/claims/{corrected['id']}"
    reviewer.post(f"{path}/reviews", {"to_status": "rejected", "reason": "Unclear."}, 200)
    ids["corrected_claim"] = corrected["id"]

    ids["registered_paper"] = researcher.post(
        f"{base}/papers",
        {"title": world.marker, "identifiers": [{"scheme": "doi", "value": "10.1000/example"}]},
    )["id"]

    relationships = researcher.get(f"{version}/relationships")["items"]
    ids["relationship"] = relationships[0]["id"]
    reviewer.post(
        f"{base}/relationships/{relationships[1]['id']}/review",
        {"to_status": "human_verified"},
        200,
    )
    methods = researcher.get(f"{base}/entities?entity_type=method")["items"]
    by_name = {item["canonical_name"]: item["id"] for item in methods}
    ids["entity"], ids["other_entity"] = by_name["WorldSim"], by_name["PushSim"]

    authors = researcher.get(f"{base}/entities?entity_type=researcher")["items"]
    ids["merged_entity"], ids["author"] = authors[0]["id"], authors[1]["id"]
    ids["merge_event"] = reviewer.post(
        f"{base}/entities/{ids['merged_entity']}/merge",
        {"target_entity_id": ids["author"], "reason": world.marker},
    )["id"]


def _analysis(world: World) -> None:
    ids, base = world.ids, world.base
    researcher, viewer = world.person(Role.RESEARCHER), world.person(Role.VIEWER)
    table = viewer.get(f"{world.project}/results")
    rows = {
        (row["paper_id"], row["subject"]["canonical_name"]): row["id"]
        for row in table["items"]
        if row["subject"]
    }
    ids["metric"] = table["metrics"][0]["metric"]["id"]
    ids["result"] = rows[ids["paper:bair_a"], "WorldSim"]
    ids["other_result"] = rows[ids["paper:bair_b"], "WorldSim"]

    ids["assessment"] = researcher.post(
        f"{world.project}/conflicts",
        {
            "side_a": {"type": "result", "id": ids["result"]},
            "side_b": {"type": "result", "id": ids["other_result"]},
        },
    )["id"]
    viewer.post(f"{world.project}/search", {"query": QUESTION}, 200)
    ids["gap_run"] = viewer.post(f"{world.project}/gap-analyses", {})["id"]
    ids["research_run"] = viewer.post(f"{world.project}/research-runs", {"question": QUESTION})[
        "id"
    ]

    hypotheses = f"{world.project}/hypotheses"
    hypothesis = researcher.post(
        hypotheses, {"statement": f"PushSim reaches an FVD below 100. {world.marker}"}
    )
    one = f"{hypotheses}/{hypothesis['id']}"
    ids["hypothesis"] = hypothesis["id"]
    researcher.post(f"{one}/evidence", {"evidence_role": "support", "claim_id": ids["claim"]}, 200)
    researcher.post(
        f"{one}/criteria",
        {"observable_outcome": f"FVD {world.marker}", "decision_rule": "Rejected above 100."},
        200,
    )
    made = researcher.post(
        f"{one}/proposals",
        {
            "design_summary": f"Evaluate PushSim. {world.marker}",
            "planned_conditions": [{"key": "dataset", "value_text": "Kinetics-600"}],
            "baselines": [{"entity_id": ids["entity"], "reported_result_id": ids["result"]}],
        },
        200,
    )
    ids["hypothesis_link"] = made["evidence"][0]["id"]
    ids["criterion"] = made["criteria"][0]["id"]
    ids["proposal"] = made["proposals"][0]["id"]
    drafted = researcher.post(
        f"{hypotheses}/drafts/from-gap", {"gap_run_id": ids["gap_run"], "candidate_index": 0}
    )
    draft = f"{hypotheses}/{drafted['id']}"
    ids["drafted_hypothesis"] = drafted["id"]
    researcher.post(f"{draft}/submit", {}, 200)
    world.person(Role.REVIEWER).post(
        f"{draft}/review", {"decision": "rejected", "rationale": world.marker}, 200
    )

    credential = world.organization.admin.post(
        f"/organizations/{ids['organization']}/ai/credentials",
        # Named after the organization, which owns it, and not after the workspace.
        {
            "provider": "groq",
            "label": f"{world.name} {ids['organization']}",
            "api_key": GROQ_KEY,
        },
    )["credential"]
    ids["credential"] = credential["id"]
    chosen = world.organization.admin.request(
        "PUT", f"{base}/ai/tasks/theme_reports", {"kind": "builtin"}
    )
    assert chosen.status_code == 200, chosen.text
    world.organization.admin.post(f"{base}/graphrag/builds", {}, 202)


def _lifecycle(world: World) -> None:
    """An export of the project, and a deletion that was called off."""
    ids, base, admin = world.ids, world.base, world.organization.admin
    ids["export"] = admin.post(f"{world.project}/exports", None, 202)["id"]
    name = f"Given up {world.marker}"
    spare = world.person(Role.RESEARCHER).post(f"{base}/projects", {"name": name})
    ids["deletion"] = admin.post(
        f"{base}/projects/{spare['id']}/deletion", {"confirm_name": name}, 202
    )["id"]
    admin.post(f"{base}/deletions/{ids['deletion']}/cancel", None, 200)


def _access(world: World) -> None:
    """A token for the workspace, and an organization that has decided about tokens."""
    ids, admin = world.ids, world.organization.admin
    settings = f"/organizations/{ids['organization']}/api-token-settings"
    for enabled in (False, True):
        assert admin.request("PUT", settings, {"enabled": enabled}).status_code == 204
    ids["api_token"] = admin.post(
        "/api-tokens",
        {
            "organization_id": ids["organization"],
            "workspace_id": ids["workspace"],
            "name": "Planted",
            "scopes": ["read"],
            "expires_in_days": 1,
        },
    )["token"]["id"]
    ids["person"] = world.person(Role.VIEWER).get("/me")["user_id"]


def _community(world: World) -> None:
    ids, base = world.ids, world.base
    viewer = world.person(Role.VIEWER)
    communities = viewer.get(f"{base}/graphrag/communities")["items"]
    ids["community"] = communities[0]["id"]
    nodes = viewer.get(f"{base}/graph/nodes?node_type=paper&limit=50")["items"]
    by_paper = {node["canonical_id"]: node["id"] for node in nodes}
    ids["node"], ids["other_node"] = by_paper[ids["paper"]], by_paper[ids["paper:terranav"]]
    around = viewer.get(f"{base}/graph/nodes/{ids['node']}/neighborhood")
    ids["edge"] = around["edges"][0]["id"]
