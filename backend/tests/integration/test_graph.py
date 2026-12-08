"""The knowledge graph end to end: derived from ingestion, rebuilt, traversed and corrected.

The exit gate of the scientific knowledge graph:
* every edge goes back to a canonical record: a relationship with evidence or an inference
  basis, a citation with the sentences that cite it, or the record a structural edge restates;
* dropping the projection and building it again gives the same nodes and edges;
* traversal never leaves the caller's tenant, workspace or project;
* graph retrieval (configuration D) does better than hybrid retrieval (C) on a relational task.

Most tests read one corpus of six generated papers, ingested once through the worker: WorldSim
and DreamFlow, two papers that build on them, a survey that cites both, and a paper that cites
neither. Tests that change the graph (merges, reviews) use a lab of their own.
"""

import json
from collections import defaultdict
from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import cli
from app.application.evaluation.retrieval import CONFIGURATIONS, RetrievalEvaluation
from app.application.graph.projection import GraphProjector
from app.composition import graph_stack
from app.core.config import Settings
from app.infrastructure.evaluation.questions import load_questions
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab, as_tenant
from tests.integration.test_retrieval import MakeShelf, Shelf, drain, run_worker, shelf, stock
from tests.support.pdf import (
    OMNIWORLD_CITES_BOTH,
    OMNIWORLD_ON_WORLDSIM,
    TERRANAV_BUILDS_ON_WORLDSIM,
    citing_papers,
    sample_paper,
    second_paper,
)

__all__ = ["drain", "shelf"]  # fixtures shared with the retrieval tests

GRAPH_FIXTURE = Path(__file__).resolve().parents[1] / "data" / "graph_benchmark"
PAPERS = {"worldsim": sample_paper(), "dreamflow": second_paper(), **citing_papers()}


# -------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def corpus(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Shelf:
    """Six papers ingested through the worker, in one project. Read-only for the tests."""
    lab = _lab(client, owner_engine, "graph")
    return stock(lab, PAPERS, list(PAPERS), lambda: run_worker(client, app_engine, object_root))


@pytest.fixture
def projector(client: TestClient) -> GraphProjector:
    return client.app.state.graph_projector  # type: ignore[no-any-return, attr-defined]


@pytest.fixture
def commands(
    test_database: TestDatabaseSettings, object_root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Operator commands against the test database."""
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=test_database.app_database_url,
        storage_backend="filesystem",
        storage_path=str(object_root),
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)


def _get(made: Shelf, path: str, expected: int = 200, **params: Any) -> Any:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return made.lab.viewer.get(f"{made.lab.base}{path}{query}", expected)


def _status(made: Shelf, path: str, **params: Any) -> int:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return made.lab.viewer.request("GET", f"{made.lab.base}{path}{query}").status_code


def _paper_node(made: Shelf, name: str) -> dict[str, Any]:
    paper_id = made.paper_id(name)
    nodes = _get(made, "/graph/nodes", node_type="paper", limit=100)["items"]
    return next(node for node in nodes if node["canonical_id"] == paper_id)


def _papers_in(subgraph: dict[str, Any]) -> set[str]:
    return {node["canonical_id"] for node in subgraph["nodes"] if node["node_type"] == "paper"}


def _span_text(made: Shelf, span_id: str) -> str:
    return " ".join(_get(made, f"/spans/{span_id}")["exact_text"].split())


def _flat(value: str) -> str:
    return " ".join(value.split())


# ------------------------------------------------------------------- canonical records
def test_reference_lists_are_read_and_resolved_to_papers_of_the_workspace(corpus: Shelf) -> None:
    citations = _get(corpus, f"/paper-versions/{corpus.version_id('omniworld')}/citations")["items"]

    assert [c["label"] for c in citations] == ["[1]", "[2]", "[3]"]
    assert [c["resolved_paper_id"] for c in citations] == [
        corpus.paper_id("worldsim"), corpus.paper_id("dreamflow"), None,
    ]  # fmt: skip
    assert citations[0]["resolution"]["by"] == "title"
    assert citations[0]["resolution"]["reader"] == "references-1"
    assert citations[2]["resolution"] is None
    # Every entry is quoted from the reference list, and the citing sentences are kept.
    assert all(c["reference_entry_span_id"] for c in citations)
    assert "WorldSim: Latent Video World Models" in _span_text(
        corpus, citations[0]["reference_entry_span_id"]
    )
    cited_by_one = {_span_text(corpus, span) for span in citations[0]["mention_span_ids"]}
    assert cited_by_one == {_flat(OMNIWORLD_CITES_BOTH), _flat(OMNIWORLD_ON_WORLDSIM)}
    assert citations[2]["mention_span_ids"] == []

    # A paper that cites nothing in the workspace has only unresolved entries.
    unresolved = _get(corpus, f"/paper-versions/{corpus.version_id('pixelleap')}/citations")
    assert [c["resolved_paper_id"] for c in unresolved["items"]] == [None]


def test_derived_relationships_name_their_basis_and_evidence(corpus: Shelf) -> None:
    by_predicate: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for name in PAPERS:
        version = corpus.version_id(name)
        for item in _get(corpus, f"/paper-versions/{version}/relationships")["items"]:
            assert item["paper_version_id"] == version
            by_predicate[item["predicate"]].append(item)

    assert {"AUTHORED_BY", "PROPOSES", "REPORTS", "MEASURED_WITH"} <= set(by_predicate)
    for items in by_predicate.values():
        for item in items:
            assert item["derivation"].startswith("relations-1/"), item
            assert item["origin"] == "extracted"
            if item["basis"] == "evidence":
                assert item["evidence"], item
                assert item["inference_rule"] is None
            else:
                assert item["basis"] == "inference"
                assert item["inference_rule"], item
                assert item["inference_inputs"], item

    # Authors printed on the title page are evidence; the span quotes the name.
    terranav = [
        item for item in by_predicate["AUTHORED_BY"]
        if item["paper_version_id"] == corpus.version_id("terranav")
    ]  # fmt: skip
    assert len(terranav) == 2
    assert {item["basis"] for item in terranav} == {"evidence"}
    names = {_span_text(corpus, item["evidence"][0]["evidence_span_id"]) for item in terranav}
    assert names == {"Eve Planner", "Finn Robotics"}
    # Each paper that says "we propose X" proposes X, with that sentence as evidence.
    names_of = {corpus.version_id(name): name for name in PAPERS}
    proposing = {names_of[item["paper_version_id"]] for item in by_predicate["PROPOSES"]}
    assert proposing == set(PAPERS) - {"omniworld"}
    # Results are reported with the table cells they were read from, waiting for review.
    assert all(item["review_status"] == "proposed" for item in by_predicate["REPORTS"])
    one = _get(corpus, f"/relationships/{by_predicate['REPORTS'][0]['id']}")
    assert one["evidence"][0]["evidence_role"] == "support"
    assert one["evidence"][0]["verification_status"] != "failed"


def test_every_edge_has_provenance_and_a_rebuild_gives_the_same_graph(
    corpus: Shelf,
    commands: None,
    capsys: pytest.CaptureFixture[str],
    owner_engine: Engine,
) -> None:
    scope = [
        "--tenant-id", str(corpus.lab.tenant_id), "--workspace-id", str(corpus.lab.workspace_id),
    ]  # fmt: skip
    status = _get(corpus, "/graph")
    assert status["projection_status"] == "current"
    assert status["node_counts"]["paper"] == len(PAPERS)
    assert status["edge_counts"]["CITES"] == 4  # TerraNav, RoadDream, and OmniWorld twice

    assert cli.main(["check-graph", *scope]) == 0
    checked = json.loads(capsys.readouterr().out)
    assert checked["problems"] == []
    assert checked["in_sync"] is True
    assert checked["projector"] == "graph-1"

    assert cli.main(["rebuild-graph", *scope]) == 0
    rebuilt = json.loads(capsys.readouterr().out)
    assert rebuilt["projection_version"] == checked["projection_version"] + 1
    assert rebuilt["fingerprint"] == checked["fingerprint"]
    assert (rebuilt["nodes"], rebuilt["edges"]) == (checked["nodes"], checked["edges"])
    assert rebuilt["derived"] == []

    # The previous version is stale and its rows are gone; the new one is what readers see.
    with owner_engine.begin() as connection:
        versions = connection.execute(
            text(
                "SELECT p.version, p.status, count(n.id) AS nodes FROM projection_versions p "
                "LEFT JOIN kg_nodes n ON n.projection_version_id = p.id "
                "WHERE p.workspace_id = :ws AND p.projection_name = 'knowledge_graph' "
                "GROUP BY p.version, p.status ORDER BY p.version"
            ),
            {"ws": corpus.lab.workspace_id},
        ).all()
    assert [(row.status, row.nodes > 0) for row in versions[-2:]] == [
        ("stale", False), ("current", True),
    ]  # fmt: skip
    assert _get(corpus, "/graph")["projection_version"] == rebuilt["projection_version"]
    assert cli.main(["check-graph", *scope]) == 0
    assert json.loads(capsys.readouterr().out)["in_sync"] is True


def test_deriving_again_changes_nothing(
    corpus: Shelf, client: TestClient, app_engine: Engine, object_root: Path,
    projector: GraphProjector,
) -> None:  # fmt: skip
    store = FilesystemBlobStore(object_root)
    stack = graph_stack(
        PostgresUnitOfWorkFactory(app_engine), lambda tenant: TenantScopedStore(store, tenant)
    )
    tenant, workspace = corpus.lab.tenant_id, corpus.lab.workspace_id
    before = projector.check(tenant, workspace)

    report = stack.relations.derive_version(tenant, workspace, UUID(corpus.version_id("terranav")))
    assert report.skipped == "already_derived"
    # Projecting every paper again, as a redelivered event does, writes the same graph.
    projector.project_papers(tenant, workspace, [UUID(corpus.paper_id(name)) for name in PAPERS])

    after = projector.check(tenant, workspace)
    assert after["fingerprint"] == before["fingerprint"]
    assert after["in_sync"] is True


# -------------------------------------------------------------------------- traversal
def test_citations_are_followed_in_both_directions(corpus: Shelf) -> None:
    worldsim, dreamflow = corpus.paper_id("worldsim"), corpus.paper_id("dreamflow")

    cited_by = _get(corpus, f"/papers/{worldsim}/citation-graph", direction="cited_by")
    assert _papers_in(cited_by) == {worldsim, corpus.paper_id("terranav"),
                                    corpus.paper_id("omniworld")}  # fmt: skip
    edges = cited_by["edges"]
    assert len(edges) == 2
    for edge in edges:
        assert edge["predicate"] == "CITES"
        assert edge["citation_id"]
        assert edge["basis"] == "evidence"
        assert edge["evidence_span_ids"], edge

    cites = _get(corpus, f"/papers/{corpus.paper_id('omniworld')}/citation-graph")
    assert _papers_in(cites) == {corpus.paper_id("omniworld"), worldsim, dreamflow}

    nobody = _get(corpus, f"/papers/{corpus.paper_id('pixelleap')}/citation-graph",
                  direction="cited_by")  # fmt: skip
    assert _papers_in(nobody) == {corpus.paper_id("pixelleap")}
    assert nobody["edges"] == []


def test_paths_and_neighbourhoods_stay_within_their_bounds(corpus: Shelf) -> None:
    worldsim, dreamflow = _paper_node(corpus, "worldsim"), _paper_node(corpus, "dreamflow")

    found = _get(corpus, "/graph/paths", source=worldsim["id"], target=dreamflow["id"])
    shortest = found["paths"][0]
    assert shortest["length"] == 2
    # Through the survey that cites both.
    middle = shortest["nodes"][1]
    assert middle["node_type"] == "paper_version"
    assert middle["paper_id"] == corpus.paper_id("omniworld")
    assert {edge["predicate"] for edge in shortest["edges"]} == {"CITES"}

    # Without citations the two papers meet only through an entity both mention.
    structural: dict[str, Any] = {"predicate": ["HAS_VERSION", "MENTIONS"]}
    assert _get(corpus, "/graph/paths", source=worldsim["id"], target=dreamflow["id"],
                max_depth=3, **structural)["paths"] == []  # fmt: skip
    longer = _get(corpus, "/graph/paths", source=worldsim["id"], target=dreamflow["id"],
                  max_depth=4, **structural)["paths"]  # fmt: skip
    assert longer
    assert longer[0]["length"] == 4
    assert longer[0]["nodes"][2]["node_type"] == "entity"

    around = _get(corpus, f"/graph/nodes/{worldsim['id']}/neighborhood")
    assert {"HAS_VERSION", "CITES", "PROPOSES"} <= {e["predicate"] for e in around["edges"]}
    assert {n["depth"] for n in around["nodes"]} == {0, 1}

    cut = _get(corpus, f"/graph/nodes/{worldsim['id']}/neighborhood", depth=2, max_nodes=4)
    assert cut["truncated"] is True
    assert len(cut["nodes"]) <= 4
    node_ids = {node["id"] for node in cut["nodes"]}
    assert all({e["source_node_id"], e["target_node_id"]} <= node_ids for e in cut["edges"])

    path = f"/graph/nodes/{worldsim['id']}/neighborhood"
    assert _status(corpus, path, depth=4) == 422
    assert _status(corpus, path, predicate="NOT_A_PREDICATE") == 422
    assert _status(corpus, f"/graph/nodes/{UUID(int=7)}/neighborhood") == 404


def test_a_project_limits_what_the_graph_shows(corpus: Shelf) -> None:
    lab = corpus.lab
    project = lab.researcher.post(f"{lab.base}/projects", {"name": "Navigation"})
    for name in ("worldsim", "terranav"):
        lab.researcher.put(f"{lab.base}/projects/{project['id']}/papers/{corpus.paper_id(name)}")
    scoped = {"project_id": project["id"]}

    worldsim = corpus.paper_id("worldsim")
    cited_by = _get(corpus, f"/papers/{worldsim}/citation-graph", direction="cited_by", **scoped)
    assert _papers_in(cited_by) == {worldsim, corpus.paper_id("terranav")}
    nodes = _get(corpus, "/graph/nodes", node_type="paper", **scoped)["items"]
    assert {node["canonical_id"] for node in nodes} == {worldsim, corpus.paper_id("terranav")}

    # A paper outside the project does not exist for a scoped request.
    dreamflow = _paper_node(corpus, "dreamflow")
    assert _status(corpus, f"/graph/nodes/{dreamflow['id']}/neighborhood", **scoped) == 404
    assert _status(corpus, f"/papers/{corpus.paper_id('dreamflow')}/citation-graph",
                   **scoped) == 404  # fmt: skip
    around = _get(corpus, f"/graph/nodes/{_paper_node(corpus, 'worldsim')['id']}/neighborhood",
                  depth=2, **scoped)  # fmt: skip
    outside = {corpus.paper_id(n) for n in ("dreamflow", "roaddream", "omniworld", "pixelleap")}
    assert not {node["paper_id"] for node in around["nodes"]} & outside
    assert not {edge["paper_id"] for edge in around["edges"]} & outside


def test_another_tenant_cannot_reach_the_graph(
    corpus: Shelf, beta: Lab, app_engine: Engine
) -> None:
    base = corpus.lab.base
    worldsim = _paper_node(corpus, "worldsim")
    for path in (
        "/graph",
        "/graph/nodes",
        f"/graph/nodes/{worldsim['id']}/neighborhood",
        f"/papers/{corpus.paper_id('worldsim')}/citation-graph",
        f"/paper-versions/{corpus.version_id('omniworld')}/citations",
        f"/paper-versions/{corpus.version_id('omniworld')}/relationships",
        "/entity-merge-candidates",
    ):
        assert beta.admin.request("GET", f"{base}{path}").status_code == 404, path

    # In its own workspace, the other tenant's identifiers name nothing.
    assert beta.admin.get(f"{beta.base}/graph")["projection_version"] is None
    assert (
        beta.admin.request(
            "GET", f"{beta.base}/graph/nodes/{worldsim['id']}/neighborhood"
        ).status_code
        == 404
    )

    # At the database, row-level security hides the rows themselves.
    with app_engine.begin() as connection:
        as_tenant(connection, beta.tenant_id)
        for table in ("kg_nodes", "kg_edges", "relationships", "paper_citations"):
            count = connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
                {"ws": corpus.lab.workspace_id},
            ).scalar_one()
            assert count == 0, table


# -------------------------------------------------------------------------- retrieval
def test_graph_retrieval_reaches_citing_sentences_that_name_no_paper(corpus: Shelf) -> None:
    question = "Which papers build on WorldSim?"

    plain = corpus.search(question, mode="hybrid")
    assert plain["graph"] is None
    found = corpus.search(question, mode="hybrid", use_graph=True)
    leads = found["graph"]
    assert {(a["type"], a["id"]) for a in leads["anchors"]} >= {
        ("paper", corpus.paper_id("worldsim"))
    }
    assert set(leads["papers"]) == {corpus.paper_id("terranav"), corpus.paper_id("omniworld")}
    assert leads["chunks"] > 0
    top = [_flat(hit["text"]) for hit in found["hits"][:5]]
    assert any(_flat(TERRANAV_BUILDS_ON_WORLDSIM) in passage for passage in top)

    # A question that names nothing in the graph is searched as before.
    plain_question = "How long does training take?"
    unrelated = corpus.search(plain_question, mode="hybrid", use_graph=True)
    assert unrelated["graph"]["anchors"] == []
    assert [h["chunk_id"] for h in unrelated["hits"]] == [
        h["chunk_id"] for h in corpus.search(plain_question, mode="hybrid")["hits"]
    ]


def test_graph_retrieval_improves_on_hybrid_on_the_relational_fixture(
    corpus: Shelf, client: TestClient, app_engine: Engine, object_root: Path
) -> None:
    store = FilesystemBlobStore(object_root)
    evaluation = RetrievalEvaluation(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        client.app.state.retrieval,  # type: ignore[attr-defined]
        resamples=200,
    )
    run = evaluation.run(
        corpus.lab.tenant_id, corpus.lab.workspace_id, UUID(corpus.project_id),
        load_questions(GRAPH_FIXTURE), benchmark="graph_fixture", configurations=CONFIGURATIONS,
    )  # fmt: skip

    outputs = run.outputs
    assert outputs is not None
    assert outputs["alignment"] == {"unaligned_spans": [], "missing_paper_versions": []}
    hybrid, graph = outputs["configurations"]["C"], outputs["configurations"]["D"]
    lineage = "citation_lineage"
    assert (
        graph["slices"]["category"][lineage]["recall@10"]["mean"]
        > hybrid["slices"]["category"][lineage]["recall@10"]["mean"]
    )
    comparison = next(
        c for c in outputs["comparisons"] if (c["baseline"], c["candidate"]) == ("C", "D")
    )
    assert comparison["difference"]["recall@10"]["mean"] > 0
    # The control questions, about one paper's own text, lose nothing.
    rows = {row["question_id"]: row for row in hybrid["questions"]}
    for row in graph["questions"]:
        if row["question_id"] in {"GQ-9104", "GQ-9105"}:
            assert row["recall@10"] >= rows[row["question_id"]]["recall@10"], row


# ------------------------------------------------------------------------ corrections
def _entity(made: Shelf, name: str) -> dict[str, Any]:
    items = _get(made, "/entities", q=name)["items"]
    return next(item for item in items if item["canonical_name"] == name)


def test_a_merge_moves_the_edges_and_undoing_it_restores_them(
    alpha: Lab, shelf: MakeShelf, drain: Callable[[], None], projector: GraphProjector
) -> None:
    made = shelf(alpha, dreamflow=second_paper(), roaddream=citing_papers()["roaddream"])
    source, target = _entity(made, "RoadDream"), _entity(made, "DreamFlow")
    papers = {made.paper_id("dreamflow"), made.paper_id("roaddream")}

    def entity_papers(entity: dict[str, Any]) -> set[str]:
        items = _get(made, f"/entities/{entity['id']}/papers")["items"]
        return {item["paper"]["canonical_id"] for item in items}

    assert entity_papers(target) == {made.paper_id("dreamflow")}
    merge_path = f"{alpha.base}/entities/{source['id']}/merge"
    body = {"target_entity_id": target["id"], "reason": "One method under two names."}
    assert alpha.researcher.request("POST", merge_path, body).status_code == 403
    event = alpha.reviewer.post(merge_path, body)
    assert (event["source_entity_id"], event["reversible"]) == (source["id"], True)
    drain()

    # Readers follow the merge: both papers now meet at one entity.
    assert entity_papers(target) == papers
    assert entity_papers(source) == papers
    assert _get(made, "/graph/nodes", q="RoadDream", node_type="entity")["items"] == []
    assert alpha.reviewer.request("POST", merge_path, body).status_code == 409

    revert_path = f"{alpha.base}/entity-merges/{event['id']}/revert"
    undone = alpha.reviewer.post(revert_path, {"reason": "They are different methods."})
    assert undone["reverts_event_id"] == event["id"]
    drain()

    assert entity_papers(target) == {made.paper_id("dreamflow")}
    assert entity_papers(source) == {made.paper_id("roaddream")}
    history = _get(made, f"/entities/{source['id']}/history")
    assert history["entity"]["status"] == "active"
    assert [m["id"] for m in history["merges"]] == [event["id"], undone["id"]]
    assert alpha.reviewer.request("POST", revert_path, {"reason": "Again."}).status_code == 409
    # Incremental updates leave the graph a full rebuild would make.
    assert projector.check(alpha.tenant_id, alpha.workspace_id)["in_sync"] is True


def test_a_reviewed_relationship_changes_its_edge(
    alpha: Lab, shelf: MakeShelf, drain: Callable[[], None], owner_engine: Engine
) -> None:
    made = shelf(alpha, terranav=citing_papers()["terranav"])
    items = _get(made, f"/paper-versions/{made.version_id('terranav')}/relationships")["items"]
    authored = next(item for item in items if item["predicate"] == "AUTHORED_BY")
    path = f"{alpha.base}/relationships/{authored['id']}/review"

    assert alpha.viewer.request("POST", path, {"to_status": "human_verified"}).status_code == 403
    reviewed = alpha.reviewer.post(path, {"to_status": "human_verified"}, 200)
    assert reviewed["review_status"] == "human_verified"
    assert reviewed["reviewer_id"] is not None
    # Disputing needs a reason.
    assert alpha.reviewer.request("POST", path, {"to_status": "disputed"}).status_code == 422
    drain()

    paper = _paper_node(made, "terranav")
    edges = _get(made, f"/graph/nodes/{paper['id']}/neighborhood")["edges"]
    edge = next(e for e in edges if e["relationship_id"] == authored["id"])
    assert edge["review_status"] == "human_verified"
    accepted = _get(made, f"/graph/nodes/{paper['id']}/neighborhood",
                    review_status="human_verified")["edges"]  # fmt: skip
    assert {e["review_status"] for e in accepted} <= {"human_verified", None}
    assert authored["id"] in {e["relationship_id"] for e in accepted}

    with owner_engine.begin() as connection:
        review = connection.execute(
            text("SELECT decision, object_type FROM human_reviews WHERE object_id = :id"),
            {"id": authored["id"]},
        ).one()
    assert (review.decision, review.object_type) == ("approved", "relationship")
