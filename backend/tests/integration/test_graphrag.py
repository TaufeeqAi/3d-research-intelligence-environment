"""The GraphRAG community index end to end: built, served, routed to and evaluated (ADR-013).

The exit gate of GraphRAG and corpus intelligence:
* a build is derived from the knowledge graph through the worker, records the configuration
  and the versions that made it, and is skipped when nothing it reads has changed;
* communities group papers that share entities and citations, and every finding of a report
  rests on evidence spans in the papers it names;
* local and global search reach community evidence for neighbourhood and corpus-level
  questions, and an answer cites that evidence, never a report;
* on the fixture benchmark, GraphRAG improves on hybrid and graph retrieval for such questions,
  and routing keeps it away from questions about one paper.

Most tests read one corpus of six generated papers in two groups that share no dataset, metric,
task or author (`themed_papers`), ingested and indexed once. Tests that change the graph or
the index use a lab of their own.
"""

import json
from collections.abc import Callable, Mapping, Sequence
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import cli
from app.application.evaluation.retrieval import GRAPHRAG_CONFIGURATIONS, RetrievalEvaluation
from app.application.graphrag.indexer import GraphRagIndexer, GraphRagSettings
from app.composition import RetrievalStack
from app.core.config import Settings
from app.domain.ai.budget import TokenBudget
from app.domain.graphrag.models import CommunityReport, Finding
from app.domain.graphrag.reports import CommunityInput, ReporterIdentity, ReportOutcome
from app.domain.ingestion.models import IngestionFailure
from app.domain.research.models import Draft, DraftCitation, DraftStatement, Passage
from app.domain.vocabulary import FailureClass, ReportKind
from app.infrastructure.evaluation.questions import load_questions
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab, as_tenant
from tests.integration.test_retrieval import (
    MakeShelf,
    Scripted,
    Shelf,
    UseSynthesizer,
    drain,
    run_worker,
    shelf,
    stock,
    use,
)
from tests.support.pdf import (
    CITYROLL_FVD,
    TRAFFICTWIN_BUILDS_ON_LANEGEN,
    TRAFFICTWIN_FVD,
    themed_papers,
)

__all__ = ["drain", "shelf", "use"]  # fixtures shared with the retrieval tests

FIXTURE = Path(__file__).resolve().parents[1] / "data" / "graphrag_benchmark"
PAPERS = themed_papers()
ROBOTS = ("graspdream", "pushworld", "armcast")
DRIVING = ("lanegen", "cityroll", "traffictwin")
THEMES = "What are the main research themes across the papers?"
AROUND_LANEGEN = "What do the papers related to LaneGen measure?"
TABLES = ("graphrag_indexes", "graphrag_communities", "graphrag_community_members")


# -------------------------------------------------------------------------- fixtures
@pytest.fixture(scope="module")
def themed(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Shelf:
    """Six papers ingested through the worker and indexed once. Read-only for the tests."""
    lab = _lab(client, owner_engine, "graphrag")

    def work() -> None:
        run_worker(client, app_engine, object_root)

    made = stock(lab, PAPERS, list(PAPERS), work)
    requested = lab.admin.post(f"{lab.base}/graphrag/builds", {}, 202)
    assert requested["created"] is True
    assert requested["build"]["status"] == "requested"
    work()
    return made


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


def _get(lab: Lab, path: str, expected: int = 200, **params: Any) -> Any:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return lab.viewer.get(f"{lab.base}{path}{query}", expected)


def _status(lab: Lab) -> dict[str, Any]:
    return _get(lab, "/graphrag")  # type: ignore[no-any-return]


def _communities(lab: Lab, **params: Any) -> list[dict[str, Any]]:
    return _get(lab, "/graphrag/communities", limit=200, **params)["items"]  # type: ignore[no-any-return]


def _detail(lab: Lab, community_id: str) -> dict[str, Any]:
    return _get(lab, f"/graphrag/communities/{community_id}")  # type: ignore[no-any-return]


def _papers(detail: Mapping[str, Any]) -> set[str]:
    return {m["canonical_id"] for m in detail["members"] if m["node_type"] == "paper"}


def _ids(made: Shelf, names: Sequence[str]) -> set[str]:
    return {made.paper_id(name) for name in names}


def _flat(value: str) -> str:
    return " ".join(value.split())


def _rank(hits: Sequence[Mapping[str, Any]], sentence: str) -> int | None:
    wanted = _flat(sentence)
    return next((i for i, hit in enumerate(hits) if wanted in _flat(hit["text"])), None)


def _actions(engine: Engine, object_id: str) -> list[str]:
    with engine.begin() as connection:
        rows = connection.execute(
            text("SELECT action FROM audit_events WHERE object_id = :id ORDER BY id"),
            {"id": object_id},
        )
        return [row.action for row in rows]


# ----------------------------------------------------------------------------- builds
def test_a_build_runs_in_the_worker_and_records_what_made_it(
    themed: Shelf, owner_engine: Engine
) -> None:
    lab = themed.lab
    status = _status(lab)

    current = status["current"]
    assert (current["status"], current["version"]) == ("current", 1)
    assert status["active"] is None
    assert status["stale"] is False
    assert [build["id"] for build in status["builds"]] == [current["id"]]
    assert current["started_at"] is not None
    assert current["finished_at"] is not None
    assert current["error"] is None
    assert current["projection_version_id"] is not None
    # What produced the build: its configuration, and the versions of every step.
    assert current["configuration"] == {
        "review_policy": "accepted",
        "include_citations": True,
        "include_mentions": True,
        "resolution": 1.0,
        "max_levels": 4,
        "min_community_size": 2,
        "max_findings": 8,
    }
    versions = current["versions"]
    assert (versions["adapter"], versions["algorithm"]) == ("graphrag-adapter-1", "louvain-1")
    assert versions["reporter"]["reporter"] == "extractive-1"
    assert versions["reporter"]["model"] is None
    counts = current["counts"]
    assert counts["communities"] == sum(level["communities"] for level in status["levels"])
    assert counts["communities"] == len(_communities(lab))
    assert counts["nodes"] > counts["communities"]
    # No model was called: every report is extractive.
    usage = current["usage"]
    assert (usage["input_tokens"], usage["model_reports"], usage["cost_estimate_usd"]) == (
        0,
        0,
        None,
    )
    assert usage["extractive_reports"] + usage["reused_reports"] == counts["communities"]
    assert _actions(owner_engine, current["id"]) == [
        "graphrag_index.requested",
        "graphrag_index.built",
    ]


def test_a_second_request_joins_the_waiting_build_and_an_unchanged_graph_is_not_rebuilt(
    alpha: Lab, shelf: MakeShelf, drain: Callable[[], None], owner_engine: Engine
) -> None:
    shelf(alpha, lanegen=PAPERS["lanegen"], traffictwin=PAPERS["traffictwin"])
    path = f"{alpha.base}/graphrag/builds"

    first = alpha.admin.post(path, {}, 202)["build"]
    again = alpha.admin.post(path, {}, 200)
    assert again["created"] is False
    assert again["build"]["id"] == first["id"]
    assert _status(alpha)["active"]["id"] == first["id"]
    assert _status(alpha)["current"] is None
    drain()
    assert _status(alpha)["current"]["id"] == first["id"]

    second = alpha.admin.post(path, {}, 202)["build"]
    assert second["version"] == 2
    drain()

    status = _status(alpha)
    assert status["current"]["id"] == first["id"]
    skipped = next(build for build in status["builds"] if build["id"] == second["id"])
    assert skipped["status"] == "skipped"
    assert skipped["counts"] == {"same_as": first["id"], "same_as_version": 1}
    assert skipped["usage"] == {}
    assert [build["version"] for build in status["builds"]] == [2, 1]
    assert _actions(owner_engine, second["id"]) == ["graphrag_index.requested"]


def test_a_reviewed_relationship_makes_the_index_stale_until_the_next_build(
    alpha: Lab, shelf: MakeShelf, drain: Callable[[], None]
) -> None:
    made = shelf(alpha, lanegen=PAPERS["lanegen"], traffictwin=PAPERS["traffictwin"])
    builds = f"{alpha.base}/graphrag/builds"
    alpha.admin.post(builds, {}, 202)
    drain()
    first = _status(alpha)["current"]

    # A relationship the index left out (only accepted ones count) is accepted by a reviewer.
    items = _get(alpha, f"/paper-versions/{made.version_id('lanegen')}/relationships")["items"]
    proposed = next(
        item for item in items
        if item["review_status"] == "proposed" and item["predicate"] == "PROPOSES"
    )  # fmt: skip
    alpha.reviewer.post(
        f"{alpha.base}/relationships/{proposed['id']}/review", {"to_status": "human_verified"}, 200
    )
    drain()

    status = _status(alpha)
    assert status["stale"] is True
    assert status["current"]["id"] == first["id"]
    assert status["current"]["stale_since"] is not None
    # The stale build is still served, and says so.
    leads = made.search(AROUND_LANEGEN, paths=["graphrag_local"])["graphrag_local"]
    assert (leads["index_version"], leads["stale"]) == (1, True)

    alpha.admin.post(builds, {}, 202)
    drain()
    status = _status(alpha)
    assert status["stale"] is False
    assert (status["current"]["version"], status["current"]["status"]) == (2, "current")
    replaced = next(build for build in status["builds"] if build["id"] == first["id"])
    assert replaced["status"] == "superseded"
    leads = made.search(AROUND_LANEGEN, paths=["graphrag_local"])["graphrag_local"]
    assert (leads["index_version"], leads["stale"]) == (2, False)


def test_the_operator_command_builds_the_index_at_once(
    alpha: Lab, shelf: MakeShelf, commands: None, capsys: pytest.CaptureFixture[str]
) -> None:
    shelf(alpha, lanegen=PAPERS["lanegen"], traffictwin=PAPERS["traffictwin"])
    scope = ["--tenant-id", str(alpha.tenant_id), "--workspace-id", str(alpha.workspace_id)]

    assert cli.main(["build-graphrag-index", *scope]) == 0
    built = json.loads(capsys.readouterr().out)
    assert (built["status"], built["version"], built["error"]) == ("current", 1, None)
    assert built["counts"]["communities"] > 0

    assert cli.main(["build-graphrag-index", *scope]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"
    assert cli.main(["build-graphrag-index", *scope, "--force"]) == 0
    forced = json.loads(capsys.readouterr().out)
    assert (forced["status"], forced["version"]) == ("current", 3)
    assert _status(alpha)["current"]["id"] == forced["index_id"]


def test_a_rebuilt_graph_with_the_same_communities_keeps_the_index_current(
    alpha: Lab, shelf: MakeShelf, commands: None, capsys: pytest.CaptureFixture[str]
) -> None:
    shelf(alpha, lanegen=PAPERS["lanegen"], traffictwin=PAPERS["traffictwin"])
    scope = ["--tenant-id", str(alpha.tenant_id), "--workspace-id", str(alpha.workspace_id)]
    assert cli.main(["build-graphrag-index", *scope]) == 0
    first = json.loads(capsys.readouterr().out)

    # A new projection version with the same content: the index reads as stale until a build
    # finds the same community graph, and then it describes the new projection too.
    assert cli.main(["rebuild-graph", *scope]) == 0
    capsys.readouterr()
    assert _status(alpha)["stale"] is True
    assert cli.main(["build-graphrag-index", *scope]) == 0
    assert json.loads(capsys.readouterr().out)["status"] == "skipped"

    status = _status(alpha)
    assert status["stale"] is False
    assert status["current"]["id"] == first["index_id"]


def test_a_workspace_without_a_graph_gets_a_failed_build(
    alpha: Lab, commands: None, capsys: pytest.CaptureFixture[str]
) -> None:
    scope = ["--tenant-id", str(alpha.tenant_id), "--workspace-id", str(alpha.workspace_id)]

    assert cli.main(["build-graphrag-index", *scope]) == 1
    failed = json.loads(capsys.readouterr().out)
    assert failed["status"] == "failed"
    assert failed["error"]["failure_class"] == "invalid_input"
    assert _status(alpha)["current"] is None


# ------------------------------------------------------------------------- communities
def test_communities_keep_the_two_groups_apart_and_nest_level_by_level(themed: Shelf) -> None:
    lab = themed.lab
    group = dict.fromkeys(_ids(themed, ROBOTS), "robots")
    group |= dict.fromkeys(_ids(themed, DRIVING), "driving")
    details = {item["id"]: _detail(lab, item["id"]) for item in _communities(lab)}

    levels = sorted({detail["level"] for detail in details.values()})
    assert levels == list(range(len(levels)))
    assert len(levels) >= 2
    for detail in details.values():
        papers = _papers(detail)
        # Nothing joins the two groups, so no community holds papers of both.
        assert len({group[paper] for paper in papers}) <= 1, detail["title"]
        assert detail["paper_count"] == len(papers)
        assert detail["entity_count"] == len(detail["members"]) - len(papers)
        assert detail["index_version"] == 1
        if detail["parent"] is not None:
            parent = details[detail["parent"]["id"]]
            assert parent["level"] == detail["level"] - 1
            assert {m["canonical_id"] for m in detail["members"]} <= {
                m["canonical_id"] for m in parent["members"]
            }
            assert detail["id"] in {child["id"] for child in parent["children"]}
        else:
            assert detail["level"] == 0

    # At the broadest level every paper is in exactly one community, and the three driving
    # papers, which share a dataset, a metric and a task, are in the same one.
    broadest = [detail for detail in details.values() if detail["level"] == 0]
    placed = [paper for detail in broadest for paper in _papers(detail)]
    assert sorted(placed) == sorted(group)
    assert _ids(themed, DRIVING) in [_papers(detail) for detail in broadest]


def test_every_finding_rests_on_evidence_in_the_papers_it_names(themed: Shelf) -> None:
    lab = themed.lab
    paper_of_version = {themed.version_id(name): themed.paper_id(name) for name in PAPERS}
    citing_sentences: list[str] = []

    for community in _communities(lab):
        assert community["report_kind"] == "extractive"
        assert community["title"]
        assert community["summary"].startswith(f"{community['paper_count']} paper")
        assert community["findings"]
        papers = _papers(_detail(lab, community["id"]))
        for finding in community["findings"]:
            assert finding["evidence_span_ids"], finding
            assert set(finding["paper_ids"]) <= papers, finding
            for span_id in finding["evidence_span_ids"]:
                span = _get(lab, f"/spans/{span_id}")
                assert paper_of_version[span["paper_version_id"]] in finding["paper_ids"]
                if finding["citation_ids"]:
                    citing_sentences.append(_flat(span["exact_text"]))

    # A citation finding points at the sentence that cites, which never names the cited paper.
    assert _flat(TRAFFICTWIN_BUILDS_ON_LANEGEN) in " ".join(citing_sentences)


def test_communities_are_listed_by_level_and_found_by_name(themed: Shelf) -> None:
    lab = themed.lab
    everything = _communities(lab)

    broadest = _communities(lab, level=0)
    assert broadest
    assert {item["level"] for item in broadest} == {0}
    assert [item["ordinal"] for item in broadest] == list(range(len(broadest)))
    assert [item["id"] for item in everything[: len(broadest)]] == [i["id"] for i in broadest]

    child = next(item for item in everything if item["parent_id"] is not None)
    siblings = _communities(lab, parent_id=child["parent_id"])
    expected = [ref["id"] for ref in _detail(lab, child["parent_id"])["children"]]
    assert sorted(item["id"] for item in siblings) == sorted(expected)
    assert child["id"] in expected

    found = _communities(lab, q="nuScenes")
    assert found
    for item in found:
        assert _papers(_detail(lab, item["id"])) <= _ids(themed, DRIVING)
    # The query is text, not a pattern.
    assert _communities(lab, q="%") == []
    paged = _get(lab, "/graphrag/communities", limit=1, offset=1)
    assert [item["id"] for item in paged["items"]] == [everything[1]["id"]]
    assert paged["index_version"] == 1

    assert _get(lab, "/graphrag/communities", 422, q="x" * 201)
    assert _get(lab, "/graphrag/communities", 422, level=-1)
    missing = "01a00000-0000-7000-8000-000000000000"
    assert _get(lab, f"/graphrag/communities/{missing}", 404)


def test_only_an_owner_can_request_a_build_and_no_other_tenant_sees_the_index(
    themed: Shelf, beta: Lab, app_engine: Engine
) -> None:
    lab = themed.lab
    builds = f"{lab.base}/graphrag/builds"
    for user in (lab.viewer, lab.researcher, lab.reviewer):
        assert user.request("POST", builds).status_code == 403
    community = _communities(lab)[0]

    for path in ("/graphrag", "/graphrag/communities", f"/graphrag/communities/{community['id']}"):
        assert beta.admin.request("GET", f"{lab.base}{path}").status_code == 404, path
    assert beta.admin.request("POST", builds).status_code == 404

    # In its own workspace, the other tenant's identifiers name nothing.
    own = beta.admin.get(f"{beta.base}/graphrag")
    assert (own["current"], own["builds"], own["levels"]) == (None, [], [])
    assert beta.admin.get(f"{beta.base}/graphrag/communities")["items"] == []
    path = f"{beta.base}/graphrag/communities/{community['id']}"
    assert beta.admin.request("GET", path).status_code == 404

    # At the database, row-level security hides the rows themselves.
    with app_engine.begin() as connection:
        as_tenant(connection, beta.tenant_id)
        for table in TABLES:
            count = connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE workspace_id = :ws"),  # noqa: S608
                {"ws": lab.workspace_id},
            ).scalar_one()
            assert count == 0, table


# --------------------------------------------------------------------------- retrieval
def test_the_router_proposes_community_search_only_for_questions_that_need_it(
    themed: Shelf,
) -> None:
    found = themed.search(THEMES, mode="hybrid")
    routing = found["routing"]
    assert routing["router"] == "router-1"
    # The default deployment routes only to the reported results; GraphRAG is proposed and
    # recorded, but runs only where it is enabled or asked for.
    assert routing["enabled"] == ["structured"]
    assert routing["proposed"] == ["text", "graphrag_global"]
    assert routing["paths"] == ["text"]
    assert routing["reasons"]["graphrag_global"] == "asks about the papers as a whole"
    assert found["graphrag_global"] is None

    around = themed.search(AROUND_LANEGEN, mode="hybrid")["routing"]
    assert around["proposed"] == ["text", "graphrag_local"]
    for question in (
        "How many frames does CityRoll generate per clip?",
        "What SSIM does GraspDream reach on BAIR Robot Pushing?",
    ):
        proposed = themed.search(question, mode="hybrid")["routing"]["proposed"]
        assert not {"graph", "graphrag_local", "graphrag_global"} & set(proposed), question


def test_global_search_reads_the_broadest_communities_for_a_question_that_names_nothing(
    themed: Shelf,
) -> None:
    lab = themed.lab
    found = themed.search(THEMES, mode="hybrid", paths=["graphrag_global"])

    assert found["routing"]["required"] == ["graphrag_global"]
    assert found["routing"]["reasons"]["graphrag_global"] == "asks about the papers as a whole"
    leads = found["graphrag_global"]
    assert (leads["selection"], leads["stale"], leads["index_version"]) == ("broadest", False, 1)
    broadest = {item["id"] for item in _communities(lab, level=0)}
    assert {item["id"] for item in leads["communities"]} == broadest
    assert all(item["score"] is None for item in leads["communities"])
    assert leads["chunks"] > 0
    papers = {hit["paper_id"] for hit in found["hits"][:10]}
    assert papers & _ids(themed, ROBOTS)
    assert papers & _ids(themed, DRIVING)

    # A question that names something a report mentions is matched to that report.
    named = themed.search("Which communities work on nuScenes?", paths=["graphrag_global"])
    leads = named["graphrag_global"]
    assert leads["selection"] == "report_match"
    assert leads["communities"][0]["score"] > 0
    for item in leads["communities"]:
        assert _papers(_detail(lab, item["id"])) <= _ids(themed, DRIVING)


def test_local_search_reaches_the_papers_around_a_named_paper(themed: Shelf) -> None:
    plain = themed.search(AROUND_LANEGEN, mode="hybrid")
    found = themed.search(AROUND_LANEGEN, mode="hybrid", paths=["graphrag_local"])

    # Naming LaneGen as a landmark does not narrow the search to LaneGen.
    assert found["plan"]["intent"] == "corpus"
    assert all(query["paper_ids"] is None for query in found["plan"]["queries"])
    leads = found["graphrag_local"]
    assert [item["anchors"] for item in leads["communities"]] == [["LaneGen"]]
    community = _detail(themed.lab, leads["communities"][0]["id"])
    assert _papers(community) == _ids(themed, DRIVING)
    # The sentences that answer never name LaneGen; the community leads to them.
    for sentence in (CITYROLL_FVD, TRAFFICTWIN_FVD):
        local = _rank(found["hits"], sentence)
        assert local is not None, sentence
        assert local < 10, sentence
        before = _rank(plain["hits"], sentence)
        assert before is None or local < before, sentence


def test_without_an_index_the_community_paths_say_why_they_found_nothing(
    alpha: Lab, shelf: MakeShelf
) -> None:
    made = shelf(alpha, lanegen=PAPERS["lanegen"])

    found = made.search(THEMES, paths=["graphrag_global", "graphrag_local"])

    assert found["graphrag_global"]["skipped"] == "no_index"
    assert found["graphrag_local"]["skipped"] == "no_index"
    assert found["graphrag_global"]["index_id"] is None
    assert found["hits"]


# ----------------------------------------------------------------------------- answers
def test_an_answer_cites_community_evidence_and_names_the_communities_it_searched(
    themed: Shelf, use: UseSynthesizer
) -> None:
    lab = themed.lab
    given: list[str] = []

    def write(passages: Sequence[Passage]) -> Draft:
        """Quote the two sentences that answer, from the passages retrieval handed over."""
        given.extend(_flat(passage.chunk.text) for passage in passages)
        statements = [
            DraftStatement(sentence, (DraftCitation(passage.key, sentence),))
            for sentence in (CITYROLL_FVD, TRAFFICTWIN_FVD)
            for passage in passages
            if _flat(sentence) in _flat(passage.chunk.text)
        ]
        return Draft(tuple(statements))

    use(Scripted(write))
    run = themed.ask(AROUND_LANEGEN, paths=["graphrag_local"])

    assert run["status"] == "succeeded"
    answer = run["answer"]
    coverage = answer["coverage"]
    assert coverage["paths"] == ["text", "graphrag_local"]
    # Asked for and proposed: the router's reason is kept.
    assert (
        coverage["path_reasons"]["graphrag_local"] == "asks about the papers around a named paper"
    )
    consulted = coverage["communities"]
    assert [(c["path"], c["index_version"], c["anchors"]) for c in consulted] == [
        ("graphrag_local", 1, ["LaneGen"])
    ]
    # Retrieval handed the synthesizer the sentences that answer, though neither names LaneGen.
    for sentence in (CITYROLL_FVD, TRAFFICTWIN_FVD):
        assert any(_flat(sentence) in passage for passage in given), sentence
    assert answer["status"] == "answered"
    cited = {citation["paper_id"] for citation in answer["citations"]}
    assert cited == _ids(themed, ("cityroll", "traffictwin"))
    # Every citation is a span of a paper, resolved again on its own; a report is never cited.
    reports = " ".join(
        [item["title"] + " " + item["summary"] for item in _communities(lab)]
        + [finding["text"] for item in _communities(lab) for finding in item["findings"]]
    )
    for citation in answer["citations"]:
        resolution = lab.viewer.get(f"{lab.base}/spans/{citation['span_id']}/resolution")
        assert resolution["resolved"] is True
        assert _flat(citation["exact_text"]) not in reports


def test_an_answer_about_a_metric_brings_the_reported_results_with_their_conditions(
    themed: Shelf,
) -> None:
    answer = themed.ask("Compare the SSIM of the methods on BAIR Robot Pushing.")["answer"]

    # The default deployment routes a question about a named metric to the reported results.
    assert answer["coverage"]["paths"] == ["text", "structured"]
    assert answer["coverage"]["path_reasons"]["structured"] == "names the metric SSIM"
    [comparison] = answer["comparisons"]
    assert (comparison["metric_name"], comparison["direction"]) == ("SSIM", "higher_is_better")
    rows = comparison["rows"]
    assert [(row["subject"], row["value_text"]) for row in rows] == [
        ("GraspDream", "0.86"),
        ("PushWorld", "0.84"),
        (None, "0.79"),  # the baseline row of GraspDream's table names no known method
    ]
    best = rows[0]
    assert best["reference"] is True
    assert best["paper_id"] == themed.paper_id("graspdream")
    assert comparison["reference_result_id"] == best["result_id"]
    assert best["comparability"] is None
    for row in rows:
        assert row["evidence_span_ids"]
        conditions = {c["key"]: c["value_text"] for c in row["conditions"]}
        assert conditions.get("dataset") == "BAIR Robot Pushing", row
    pushworld = rows[1]
    assert pushworld["paper_id"] == themed.paper_id("pushworld")
    assert pushworld["comparability"]["same_metric"] is True
    assert pushworld["comparability"]["differing"] == []
    # A statement that states a reported value and cites its evidence names the result.
    stated = {result for statement in answer["statements"] for result in statement["results"]}
    assert stated <= {row["result_id"] for row in rows}
    assert best["result_id"] in stated


# -------------------------------------------------------------------------- evaluation
def test_graphrag_helps_corpus_questions_and_routing_keeps_it_from_simple_ones(
    themed: Shelf, client: TestClient, app_engine: Engine, object_root: Path
) -> None:
    store = FilesystemBlobStore(object_root)
    evaluation = RetrievalEvaluation(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        client.app.state.retrieval,  # type: ignore[attr-defined]
        resamples=200,
    )
    run = evaluation.run(
        themed.lab.tenant_id, themed.lab.workspace_id, UUID(themed.project_id),
        load_questions(FIXTURE), benchmark="graphrag_fixture",
        configurations=GRAPHRAG_CONFIGURATIONS,
    )  # fmt: skip

    outputs = run.outputs
    assert outputs is not None
    assert outputs["alignment"] == {"unaligned_spans": [], "missing_paper_versions": []}
    configurations = outputs["configurations"]
    assert list(configurations) == ["A", "B", "C", "D", "E", "R"]
    rows = {
        name: {row["question_id"]: row for row in configuration["questions"]}
        for name, configuration in configurations.items()
    }
    # The corpus-level and the neighbourhood question: community search finds evidence that
    # hybrid and graph retrieval miss.
    for question in ("GQ-9201", "GQ-9202"):
        for candidate in ("E", "R"):
            for baseline in ("C", "D"):
                assert (
                    rows[candidate][question]["recall@10"] > rows[baseline][question]["recall@10"]
                ), (question, candidate, baseline)
    # Questions about one paper: routing sends them nowhere near GraphRAG, so they lose
    # nothing, while running GraphRAG for every question (E) can push the answer down.
    for question in ("GQ-9204", "GQ-9205"):
        for metric in ("recall@10", "ndcg@10"):
            assert rows["R"][question][metric] >= rows["C"][question][metric], (question, metric)
            assert rows["R"][question][metric] >= rows["E"][question][metric], (question, metric)
    routed = configurations["R"]["paths_run"]
    assert routed.get("graphrag_global", 0) + routed.get("graphrag_local", 0) == 3
    assert configurations["E"]["paths_run"]["graphrag_local"] == 5
    comparison = next(
        c for c in outputs["comparisons"] if (c["baseline"], c["candidate"]) == ("C", "R")
    )
    assert comparison["difference"]["recall@10"]["mean"] > 0
    # The run says which community index it measured, so it can be repeated.
    status = _status(themed.lab)
    recorded = run.inputs["graphrag_index"]
    assert (recorded["index_id"], recorded["version"], recorded["stale"]) == (
        status["current"]["id"], status["current"]["version"], status["stale"]
    )  # fmt: skip
    assert recorded["versions"]


def test_the_evaluation_command_compares_the_configurations_it_is_given(
    themed: Shelf,
    commands: None,
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    # The command shares the API's index, as two processes share a server.
    state = client.app.state  # type: ignore[attr-defined]
    stack = RetrievalStack(
        state.search_index, state.indexing, state.retrieval, state.research, None
    )
    monkeypatch.setattr(cli, "retrieval_stack", lambda *arguments, **keywords: stack)
    scope = [
        "--tenant-id", str(themed.lab.tenant_id), "--workspace-id", str(themed.lab.workspace_id),
        "--project-id", themed.project_id,
    ]  # fmt: skip

    code = cli.main(
        ["evaluate-retrieval", *scope, "--questions", str(FIXTURE), "--configurations", "c, R"]
    )

    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert set(summary["metrics"]) == {"C", "R"}
    assert [(c["baseline"], c["candidate"]) for c in summary["comparisons"]] == [("C", "R")]


# -------------------------------------------------------------------- model reporters
class ScriptedReporter:
    """A community reporter that follows a script: a report, a failure, or an empty report."""

    def __init__(self, script: Callable[[int, CommunityInput], ReportOutcome]) -> None:
        self._script = script
        self.calls: list[Mapping[UUID, str]] = []

    @property
    def identity(self) -> ReporterIdentity:
        return ReporterIdentity(
            "test", "scripted", "test-community-report", "1", "Describe the community.", {}
        )

    def report(
        self,
        community: CommunityInput,
        evidence: Mapping[UUID, str],
        *,
        max_findings: int,
        budget: TokenBudget,
    ) -> ReportOutcome:
        self.calls.append(evidence)
        return self._script(len(self.calls), community)


def _grounded(community: CommunityInput) -> ReportOutcome:
    link = next(link for link in community.links if link.evidence_span_ids)
    finding = Finding(
        "These papers share a dataset.",
        evidence_span_ids=tuple(link.evidence_span_ids[:1]),
        paper_ids=tuple(sorted(link.paper_ids)),
    )
    report = CommunityReport("Scripted", "A scripted report.", (finding,), ReportKind.MODEL)
    return ReportOutcome(report, input_tokens=1000, output_tokens=200)


def test_model_reports_fall_back_to_extractive_ones_and_the_build_says_why(
    alpha: Lab, shelf: MakeShelf, app_engine: Engine
) -> None:
    shelf(alpha, **PAPERS)
    units = PostgresUnitOfWorkFactory(app_engine)

    def script(call: int, community: CommunityInput) -> ReportOutcome:
        if call == 2:
            raise IngestionFailure(FailureClass.PROVIDER_ERROR, "overloaded")
        if call == 3:
            empty = CommunityReport("Empty", "No grounded findings.", (), ReportKind.MODEL)
            return ReportOutcome(empty, input_tokens=900, output_tokens=100)
        return _grounded(community)

    reporter = ScriptedReporter(script)
    built = GraphRagIndexer(units, reporter=reporter).build(alpha.tenant_id, alpha.workspace_id)

    assert built.status.value == "current"
    usage = built.usage
    assert usage["model_failures"] == 1
    assert usage["fallbacks"] == {"provider_error": 1, "no_grounded_findings": 1}
    assert usage["extractive_reports"] == 2
    assert usage["model_reports"] == len(reporter.calls) - 2
    assert usage["input_tokens"] == 1000 * usage["model_reports"] + 900
    assert built.versions["reporter"]["model"] == "scripted"
    assert built.versions["reporter"]["prompt_sha256"]
    # The reporter was given the text of the evidence it may quote.
    assert all(evidence for evidence in reporter.calls)
    kinds = [item["report_kind"] for item in _communities(alpha)]
    assert kinds.count("extractive") >= 2
    assert "model" in kinds
    for item in _communities(alpha):
        assert item["findings"]

    # After three failures in a row the rest of the build stops calling the model.
    def failing(call: int, community: CommunityInput) -> ReportOutcome:
        raise IngestionFailure(FailureClass.PROVIDER_ERROR, "overloaded")

    reporter = ScriptedReporter(failing)
    rebuilt = GraphRagIndexer(units, reporter=reporter).build(
        alpha.tenant_id, alpha.workspace_id, force=True
    )
    assert len(reporter.calls) == 3
    assert rebuilt.usage["fallbacks"]["provider_error"] == 3
    assert rebuilt.usage["fallbacks"]["provider_failing"] >= 1

    # A budget too small for any report means no model call at all.
    reporter = ScriptedReporter(lambda call, community: _grounded(community))
    tight = GraphRagIndexer(
        units, reporter=reporter, settings=GraphRagSettings(report_token_budget=1_000)
    ).build(alpha.tenant_id, alpha.workspace_id, force=True)
    assert reporter.calls == []
    assert tight.usage["model_reports"] == 0
    assert set(tight.usage["fallbacks"]) == {"token_budget"}
    # Only the last two builds keep their communities.
    with app_engine.begin() as connection:
        as_tenant(connection, alpha.tenant_id)
        kept = connection.execute(
            text("SELECT DISTINCT index_id FROM graphrag_communities WHERE workspace_id = :ws"),
            {"ws": alpha.workspace_id},
        ).scalars()
        assert set(kept) == {rebuilt.id, tight.id}
