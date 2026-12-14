"""The graph scene end to end: what the research map draws, and the evidence behind each line.

The exit gate of the research map (ADR-028):
* the scene is the current graph build, folded to papers and entities, bounded and scoped to
  the caller's workspace and project;
* every edge it draws resolves, through the graph edges it names, to canonical records and
  quoted evidence spans;
* the semantic map places papers by their text vectors and says when those vectors measure
  wording rather than meaning.

Most tests read one corpus of six generated papers in two themes (`themed_papers`), ingested,
projected and grouped into communities once. A test that changes the graph uses a lab of its own.
"""

from collections.abc import Callable
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.conftest import Lab, _lab
from tests.integration.test_retrieval import MakeShelf, Shelf, drain, run_worker, shelf, stock
from tests.support.pdf import citing_papers, themed_papers

__all__ = ["drain", "shelf"]  # fixtures shared with the retrieval tests

PAPERS = themed_papers()
ROBOTS = ("graspdream", "pushworld", "armcast")
DRIVING = ("lanegen", "cityroll", "traffictwin")
FOLDED_AWAY = {"HAS_VERSION", "HAS_EXPERIMENT", "HAS_RESULT", "REPORTS"}


@pytest.fixture(scope="module")
def themed(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Shelf:
    """Six papers ingested, projected and grouped into communities once. Read-only."""
    lab = _lab(client, owner_engine, "scene")

    def work() -> None:
        run_worker(client, app_engine, object_root)

    made = stock(lab, PAPERS, list(PAPERS), work)
    lab.admin.post(f"{lab.base}/graphrag/builds", {}, 202)
    work()
    return made


def _get(lab: Lab, path: str, expected: int = 200, **params: Any) -> Any:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return lab.viewer.get(f"{lab.base}{path}{query}", expected)


def _status(lab: Lab, path: str, **params: Any) -> int:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return lab.viewer.request("GET", f"{lab.base}{path}{query}").status_code


def _evidence(lab: Lab, edge_ids: list[str], **params: Any) -> dict[str, Any]:
    found: dict[str, Any] = {"items": [], "missing": []}
    for start in range(0, len(edge_ids), 100):
        page = _get(lab, "/graph/edges/evidence", edge_id=edge_ids[start : start + 100], **params)
        found["items"] += page["items"]
        found["missing"] += page["missing"]
    return found


# ------------------------------------------------------------------------------ scene
def test_the_scene_shows_papers_and_entities_joined_by_folded_edges(themed: Shelf) -> None:
    lab = themed.lab
    scene = _get(lab, "/graph/scene")
    status = _get(lab, "/graph")

    assert scene["projection_version"] == status["projection_version"]
    assert scene["granularity"] == "research"
    assert scene["truncated"] is False
    assert scene["focus_node_id"] is None
    nodes = {node["id"]: node for node in scene["nodes"]}
    assert (scene["total_nodes"], scene["total_edges"]) == (len(nodes), len(scene["edges"]))
    assert {node["node_type"] for node in nodes.values()} == {"paper", "entity"}
    papers = {n["canonical_id"] for n in nodes.values() if n["kind"] == "paper"}
    assert papers == {themed.paper_id(name) for name in PAPERS}
    for node in nodes.values():
        if node["kind"] == "paper":
            assert node["first_year"] == node["year"]
        else:
            assert node["year"] is None
            assert node["kind"] == node["kind"].lower() != "entity"

    edges = scene["edges"]
    assert edges
    assert not {edge["predicate"] for edge in edges} & FOLDED_AWAY
    degree: dict[str, int] = dict.fromkeys(nodes, 0)
    for edge in edges:
        assert edge["source"] in nodes
        assert edge["target"] in nodes
        assert edge["source"] != edge["target"]
        assert 1 <= len(edge["graph_edge_ids"]) <= min(edge["weight"], 50)
        if edge["structural"]:
            assert edge["review_statuses"] == {}
        else:
            assert sum(edge["review_statuses"].values()) == edge["weight"]
        degree[edge["source"]] += 1
        degree[edge["target"]] += 1
    assert {node_id: node["degree"] for node_id, node in nodes.items()} == degree
    # A result measured with a metric is drawn as its paper's edge to the metric.
    assert any(
        edge["predicate"] == "MEASURED_WITH" and nodes[edge["source"]]["kind"] == "paper"
        for edge in edges
    )
    # The same request names the same edges.
    assert [edge["id"] for edge in _get(lab, "/graph/scene")["edges"]] == [e["id"] for e in edges]


def test_the_scene_carries_the_communities_of_the_current_build(themed: Shelf) -> None:
    lab = themed.lab
    scene = _get(lab, "/graph/scene")
    index = _get(lab, "/graphrag")

    assert scene["community_index_version"] == index["current"]["version"]
    assert scene["community_index_stale"] is False
    communities = {item["id"]: item for item in scene["communities"]}
    assert communities
    sizes: dict[str, int] = dict.fromkeys(communities, 0)
    for node in scene["nodes"]:
        for community_id in node["community_ids"]:
            sizes[community_id] += 1
    assert sizes == {cid: item["size"] for cid, item in communities.items()}
    levels = [communities[cid]["level"] for node in scene["nodes"] for cid in node["community_ids"]]
    assert 0 in levels
    # The driving papers, which share a dataset, a metric and a task, share a broadest
    # community that no robot paper is in.
    by_paper = {n["canonical_id"]: n for n in scene["nodes"] if n["kind"] == "paper"}
    broadest = {
        name: next(cid for cid in by_paper[themed.paper_id(name)]["community_ids"]
                   if communities[cid]["level"] == 0)
        for name in PAPERS
    }  # fmt: skip
    assert len({broadest[name] for name in DRIVING}) == 1
    assert broadest["lanegen"] not in {broadest[name] for name in ROBOTS}


def test_records_granularity_draws_every_node_of_the_build(themed: Shelf) -> None:
    lab = themed.lab
    scene = _get(lab, "/graph/scene", granularity="records")
    status = _get(lab, "/graph")

    kinds = {node["kind"] for node in scene["nodes"]}
    assert {"paper", "paper_version", "experiment", "result"} <= kinds
    assert len(scene["nodes"]) == sum(status["node_counts"].values())
    assert sum(edge["weight"] for edge in scene["edges"]) == sum(status["edge_counts"].values())
    assert "HAS_VERSION" in {edge["predicate"] for edge in scene["edges"]}
    # A record takes the year of its paper.
    years = {n["canonical_id"]: n["year"] for n in scene["nodes"] if n["kind"] == "paper"}
    results = [node for node in scene["nodes"] if node["kind"] == "result"]
    assert results
    for node in results:
        assert node["year"] is None
        assert node["first_year"] == years[node["paper_id"]]


def test_a_focus_keeps_the_neighbourhood_of_its_anchor(themed: Shelf) -> None:
    lab = themed.lab
    result = _get(lab, "/graph/nodes", node_type="result", limit=1)["items"][0]
    paper = next(
        node for node in _get(lab, "/graph/nodes", node_type="paper", limit=100)["items"]
        if node["canonical_id"] == result["paper_id"]
    )  # fmt: skip

    scene = _get(lab, "/graph/scene", focus_node_id=result["id"], depth=1)

    assert scene["focus_node_id"] == paper["id"]
    assert scene["nodes"][0]["id"] == paper["id"]
    others = {node["id"] for node in scene["nodes"]} - {paper["id"]}
    assert others
    touching = {e["source"] for e in scene["edges"]} | {e["target"] for e in scene["edges"]}
    assert others <= touching
    full = _get(lab, "/graph/scene")
    assert len(scene["nodes"]) < len(full["nodes"])
    wider = _get(lab, "/graph/scene", focus_node_id=result["id"], depth=3)
    assert len(wider["nodes"]) >= len(scene["nodes"])

    assert _status(lab, "/graph/scene", focus_node_id=str(UUID(int=7))) == 404
    assert _status(lab, "/graph/scene", focus_node_id=result["id"], depth=0) == 422
    assert _status(lab, "/graph/scene", focus_node_id=result["id"], depth=4) == 422


def test_the_scene_is_bounded(themed: Shelf) -> None:
    lab = themed.lab
    full = _get(lab, "/graph/scene")
    cut = _get(lab, "/graph/scene", limit=3)

    assert cut["truncated"] is True
    assert len(cut["nodes"]) == 3
    assert (cut["total_nodes"], cut["total_edges"]) == (len(full["nodes"]), len(full["edges"]))
    kept = {node["id"] for node in cut["nodes"]}
    assert all(e["source"] in kept and e["target"] in kept for e in cut["edges"])
    best = sorted(full["nodes"], key=lambda node: -node["degree"])[0]
    assert best["id"] in kept
    for limit in (0, 5001):
        assert _status(lab, "/graph/scene", limit=limit) == 422
    assert _status(lab, "/graph/scene", granularity="everything") == 422


def test_a_project_limits_the_scene_and_its_evidence(themed: Shelf) -> None:
    lab = themed.lab
    project = lab.researcher.post(f"{lab.base}/projects", {"name": "Robots"})
    for name in ROBOTS:
        lab.researcher.put(f"{lab.base}/projects/{project['id']}/papers/{themed.paper_id(name)}")
    scoped = {"project_id": project["id"]}
    robots = {themed.paper_id(name) for name in ROBOTS}

    scene = _get(lab, "/graph/scene", **scoped)
    assert {n["canonical_id"] for n in scene["nodes"] if n["kind"] == "paper"} == robots
    assert {n["paper_id"] for n in scene["nodes"] if n["paper_id"]} <= robots

    # An edge of a driving paper is outside the project, so its evidence is not shown.
    full = _get(lab, "/graph/scene")
    driving = {n["id"] for n in full["nodes"] if n["kind"] == "paper"
               and n["canonical_id"] not in robots}  # fmt: skip
    outside = next(e for e in full["edges"] if e["source"] in driving)
    inside = scene["edges"][0]
    wanted = [outside["graph_edge_ids"][0], inside["graph_edge_ids"][0]]
    found = _get(lab, "/graph/edges/evidence", edge_id=wanted, **scoped)
    assert found["missing"] == [outside["graph_edge_ids"][0]]
    assert [item["edge"]["id"] for item in found["items"]] == [inside["graph_edge_ids"][0]]

    layout = _get(lab, "/graph/scene/semantic", **scoped)
    assert {point["paper_id"] for point in layout["points"]} == robots
    assert layout["papers_total"] == len(ROBOTS)


# --------------------------------------------------------------------------- evidence
def test_every_edge_of_the_scene_resolves_to_canonical_evidence(themed: Shelf) -> None:
    lab = themed.lab
    scene = _get(lab, "/graph/scene")
    nodes = {node["id"]: node for node in scene["nodes"]}
    named = [graph_edge for edge in scene["edges"] for graph_edge in edge["graph_edge_ids"]]

    found = _evidence(lab, named)

    assert found["missing"] == []
    assert sorted(item["edge"]["id"] for item in found["items"]) == sorted(named)
    by_id = {item["edge"]["id"]: item for item in found["items"]}
    quoted = 0
    for edge in scene["edges"]:
        evidence = [by_id[graph_edge] for graph_edge in edge["graph_edge_ids"]]
        spans = {q["span_id"] for item in evidence for q in item["quotes"]}
        assert len(spans) <= edge["evidence_count"]
        for item in evidence:
            graph_edge = item["edge"]
            assert graph_edge["predicate"] == edge["predicate"]
            # Each graph edge names its canonical source: a statement, a citation or a record.
            assert (
                graph_edge["relationship_id"]
                or graph_edge["citation_id"]
                or (graph_edge["record_id"])
            )
            # Its two nodes anchor to the two ends of the line drawn.
            for end, node in (("source", item["source"]), ("target", item["target"])):
                anchor = nodes[edge[end]]
                if node["node_type"] in ("paper", "entity"):
                    assert node["id"] == anchor["id"]
                else:
                    assert node["paper_id"] == anchor["canonical_id"]
            for quote in item["quotes"]:
                span = _get(lab, f"/spans/{quote['span_id']}")
                assert quote["paper_version_id"] == span["paper_version_id"]
                assert quote["text"] == span["exact_text"][:600] or quote["truncated"]
                quoted += 1
            if graph_edge["relationship_id"]:
                record = _get(lab, f"/relationships/{graph_edge['relationship_id']}")
                linked = [link["evidence_span_id"] for link in record["evidence"]]
                assert [q["span_id"] for q in item["quotes"]] == graph_edge["evidence_span_ids"][
                    :10
                ]
                assert set(graph_edge["evidence_span_ids"]) <= set(linked)
    assert quoted > 0


def test_edge_evidence_takes_one_to_a_hundred_edges(themed: Shelf) -> None:
    lab = themed.lab
    unknown = str(UUID(int=9))
    assert _get(lab, "/graph/edges/evidence", edge_id=[unknown])["missing"] == [unknown]
    assert _status(lab, "/graph/edges/evidence") == 422
    too_many = [str(UUID(int=n)) for n in range(1, 102)]
    assert _status(lab, "/graph/edges/evidence", edge_id=too_many) == 422


def test_a_rejected_statement_is_drawn_only_when_asked_for(
    alpha: Lab, shelf: MakeShelf, drain: Callable[[], None]
) -> None:
    made = shelf(alpha, terranav=citing_papers()["terranav"])
    items = _get(alpha, f"/paper-versions/{made.version_id('terranav')}/relationships")["items"]
    authored = next(item for item in items if item["predicate"] == "AUTHORED_BY")
    alpha.reviewer.post(
        f"{alpha.base}/relationships/{authored['id']}/review",
        {"to_status": "rejected", "reason": "not an author of this paper"},
        200,
    )
    drain()

    def statuses(scene: dict[str, Any]) -> dict[str, int]:
        counts: dict[str, int] = {}
        for edge in scene["edges"]:
            if edge["predicate"] == "AUTHORED_BY":
                for status, count in edge["review_statuses"].items():
                    counts[status] = counts.get(status, 0) + count
        return counts

    assert "rejected" not in statuses(_get(alpha, "/graph/scene"))
    assert statuses(_get(alpha, "/graph/scene", include_rejected="true"))["rejected"] == 1


# --------------------------------------------------------------------------- semantic
def test_the_semantic_map_places_papers_and_names_its_basis(themed: Shelf) -> None:
    layout = _get(themed.lab, "/graph/scene/semantic")

    assert layout["skipped"] is None
    assert layout["basis"] == "lexical"  # the built-in hashing embedder measures wording
    assert layout["embedder"].startswith("builtin/feature-hashing@")
    assert layout["papers_total"] == len(PAPERS)
    assert {point["paper_id"] for point in layout["points"]} == {
        themed.paper_id(name) for name in PAPERS
    }
    assert len(layout["explained_variance"]) == 3
    for point in layout["points"]:
        assert all(-1.0 <= point[axis] <= 1.0 for axis in ("x", "y", "z"))


def test_a_workspace_without_papers_has_no_map_and_no_scene(beta: Lab) -> None:
    layout = _get(beta, "/graph/scene/semantic")
    assert layout["points"] == []
    assert layout["skipped"]
    assert _status(beta, "/graph/scene") == 404
    assert _status(beta, "/graph/edges/evidence", edge_id=[str(UUID(int=9))]) == 404


def test_another_tenant_cannot_draw_the_graph(themed: Shelf, beta: Lab) -> None:
    base = themed.lab.base
    edge = _get(themed.lab, "/graph/scene")["edges"][0]
    for path in (
        "/graph/scene",
        "/graph/scene/semantic",
        f"/graph/edges/evidence?edge_id={edge['graph_edge_ids'][0]}",
    ):
        assert beta.admin.request("GET", f"{base}{path}").status_code == 404, path
    # In its own workspace, the other tenant's edge names nothing.
    assert _status(beta, "/graph/scene") == 404
