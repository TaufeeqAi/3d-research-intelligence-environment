"""The API additions the web research workspace relies on.

* who the caller is, with their organizations' names and what each role allows;
* how much a workspace holds, for its overview page;
* naming paper versions in batches, for lists of records that only carry a version;
* taking a paper out of a project;
* the queue of relationships waiting for review, with the names of what they connect;
* results across a project's papers, each compared with a chosen reference result;
* a research question answered with its stages streamed as they finish.
"""

import json
from pathlib import Path
from typing import Any
from urllib.parse import urlencode
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine

from tests.integration.conftest import Lab, _lab
from tests.integration.test_retrieval import MakeShelf, Shelf, drain, run_worker, shelf, stock
from tests.support.pdf import sample_paper, second_paper, table_paper

__all__ = ["drain", "shelf"]  # fixtures shared with the retrieval tests


@pytest.fixture(scope="module")
def corpus(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Shelf:
    """WorldSim, DreamFlow and PushSim, ingested through the worker, in one project.

    WorldSim and PushSim report FVD in a results table, on different datasets. Read-only.
    """
    lab = _lab(client, owner_engine, "workspace")
    papers = {
        "worldsim": sample_paper(),
        "dreamflow": second_paper(),
        "pushsim": table_paper(
            "PushSim: Video Prediction for Robot Pushing", "PushSim", "BAIR Robot Pushing", "88.2"
        ),
    }
    return stock(lab, papers, list(papers), lambda: run_worker(client, app_engine, object_root))


def _get(made: Shelf, path: str, expected: int = 200, **params: Any) -> Any:
    query = f"?{urlencode(params, doseq=True)}" if params else ""
    return made.lab.viewer.get(f"{made.lab.base}{path}{query}", expected)


def _events(body: str) -> list[tuple[str, dict[str, Any]]]:
    """Server-sent events as (name, data) pairs; comment lines are skipped."""
    events = []
    for block in body.strip().split("\n\n"):
        fields = dict(
            line.split(": ", 1) for line in block.splitlines() if not line.startswith(":")
        )
        if fields:
            events.append((fields["event"], json.loads(fields["data"])))
    return events


# ---------------------------------------------------------------------------- identity
def test_me_names_each_organization_and_what_the_role_allows_there(alpha: Lab) -> None:
    [researcher] = alpha.researcher.get("/me")["roles"]
    [reviewer] = alpha.reviewer.get("/me")["roles"]

    assert researcher["organization_id"] == str(alpha.organization_id)
    assert researcher["organization_name"] == "Alpha Lab"
    assert researcher["role"] == "researcher"
    assert "write_library" in researcher["permissions"]
    assert "review" not in researcher["permissions"]
    assert reviewer["permissions"] == ["read", "review"]


# ---------------------------------------------------------------------------- overview
def test_the_overview_counts_what_the_workspace_holds(corpus: Shelf) -> None:
    overview = _get(corpus, "/overview")

    assert overview["papers"] == 3
    assert overview["paper_versions"] == 3
    assert overview["projects"] == 1
    assert overview["ingestion"] == {"COMPLETED": 3}
    assert overview["entities"] > 0
    # The counts agree with the listings they summarise.
    claims = _get(corpus, "/claims", limit=200)["items"]
    assert sum(overview["claims"].values()) == len(claims)
    proposed = _get(corpus, "/relationships", review_status="proposed", limit=200)["items"]
    assert overview["relationships"].get("proposed", 0) == len(proposed)
    assert overview["conflicts"] == {}
    assert overview["hypotheses"] == {}


def test_the_overview_counts_only_the_latest_job_of_a_version_and_open_projects(
    alpha: Lab, beta: Lab
) -> None:
    empty = alpha.viewer.get(f"{alpha.base}/overview")
    assert empty == {
        "papers": 0,
        "paper_versions": 0,
        "projects": 0,
        "entities": 0,
        "ingestion": {},
        "claims": {},
        "results": {},
        "relationships": {},
        "conflicts": {},
        "hypotheses": {},
    }

    alpha.researcher.post(f"{alpha.base}/projects", {"name": "Driving"})
    assert alpha.viewer.get(f"{alpha.base}/overview")["projects"] == 1
    # Another tenant's workspace is not found, whatever the caller's role at home.
    assert beta.admin.request("GET", f"{alpha.base}/overview").status_code == 404


# ----------------------------------------------------------------------------- library
def test_versions_are_named_by_their_paper_title_and_label(corpus: Shelf, beta: Lab) -> None:
    ids = [corpus.version_id("worldsim"), corpus.version_id("dreamflow"), str(uuid4())]

    items = _get(corpus, "/paper-versions", ids=ids)["items"]

    by_id = {item["id"]: item for item in items}
    assert set(by_id) == set(ids[:2])  # an unknown identifier is left out, not reported
    worldsim = by_id[corpus.version_id("worldsim")]
    paper = _get(corpus, f"/papers/{corpus.paper_id('worldsim')}")
    assert worldsim["paper_title"] == paper["title"]
    assert worldsim["paper_id"] == paper["id"]
    assert worldsim["version_label"] == "v1"
    # Another tenant asking about these versions in its own workspace learns nothing.
    assert beta.viewer.get(f"{beta.base}/paper-versions?ids={ids[0]}")["items"] == []


def test_versions_are_named_at_most_two_hundred_at_a_time(corpus: Shelf) -> None:
    _get(corpus, "/paper-versions", 422, ids=[str(uuid4()) for _ in range(201)])


# ---------------------------------------------------------------------------- projects
def test_a_paper_can_be_taken_out_of_a_project_and_stays_in_the_library(alpha: Lab) -> None:
    paper = alpha.paper()
    project = alpha.researcher.post(f"{alpha.base}/projects", {"name": "Driving"})
    path = f"{alpha.base}/projects/{project['id']}/papers/{paper['id']}"
    alpha.researcher.put(path)

    assert alpha.viewer.request("DELETE", path).status_code == 403
    assert alpha.researcher.request("DELETE", path).status_code == 204

    listed = alpha.viewer.get(f"{alpha.base}/projects/{project['id']}/papers")["items"]
    assert listed == []
    assert alpha.viewer.get(f"{alpha.base}/papers/{paper['id']}")["id"] == paper["id"]
    assert alpha.researcher.request("DELETE", path).status_code == 404


# ------------------------------------------------------------------------ review queue
def test_relationships_waiting_for_review_are_listed_with_the_names_they_connect(
    alpha: Lab, shelf: MakeShelf
) -> None:
    made = shelf(alpha, select=("worldsim",))
    queue = _get(made, "/relationships", review_status="proposed")["items"]
    assert queue, "the rule-based extractor leaves relationships for a person to review"
    assert all(item["review_status"] == "proposed" for item in queue)
    first = queue[0]
    assert first["subject_label"]
    assert first["object_label"]

    alpha.reviewer.post(
        f"{alpha.base}/relationships/{first['id']}/review", {"to_status": "human_verified"}, 200
    )

    remaining = _get(made, "/relationships", review_status="proposed")["items"]
    assert first["id"] not in {item["id"] for item in remaining}
    confirmed = _get(made, "/relationships", review_status="human_verified")["items"]
    assert [item["id"] for item in confirmed] == [first["id"]]
    assert confirmed[0]["subject_label"] == first["subject_label"]


def test_relationships_of_a_version_carry_the_names_they_connect(corpus: Shelf) -> None:
    items = _get(corpus, f"/paper-versions/{corpus.version_id('worldsim')}/relationships")["items"]
    title = _get(corpus, f"/papers/{corpus.paper_id('worldsim')}")["title"]

    from_paper = [item for item in items if item["subject_type"] == "paper"]
    assert from_paper
    assert {item["subject_label"] for item in from_paper} == {title}
    assert all(item["object_label"] for item in items)


# ---------------------------------------------------------------------------- results
def test_project_results_are_listed_best_first_for_the_most_used_metric(corpus: Shelf) -> None:
    table = _get(corpus, f"/projects/{corpus.project_id}/results")

    assert table["metric"]["canonical_name"] == "FVD"
    assert table["metrics"][0]["metric"]["canonical_name"] == "FVD"
    assert table["reference_result_id"] is None
    rows = table["items"]
    numbers = [row["value_numeric"] for row in rows if row["value_numeric"] is not None]
    assert numbers == sorted(numbers)  # FVD: lower is better
    assert {row["paper_id"] for row in rows} == {
        corpus.paper_id("worldsim"), corpus.paper_id("pushsim"),
    }  # fmt: skip
    pushsim = next(row for row in rows if row["paper_id"] == corpus.paper_id("pushsim"))
    assert pushsim["paper_title"] == "PushSim: Video Prediction for Robot Pushing"
    assert pushsim["version_label"] == "v1"
    assert all(row["comparability"] is None for row in rows)


def test_each_row_says_whether_it_is_comparable_with_the_reference_and_why(
    corpus: Shelf,
) -> None:
    rows = _get(corpus, f"/projects/{corpus.project_id}/results")["items"]
    worldsim = next(
        r for r in rows if r["subject"] and r["subject"]["canonical_name"] == "WorldSim"
    )
    baseline = next(
        r for r in rows if r["paper_id"] == corpus.paper_id("worldsim") and r is not worldsim
    )
    pushsim = next(r for r in rows if r["paper_id"] == corpus.paper_id("pushsim"))

    table = _get(
        corpus, f"/projects/{corpus.project_id}/results", reference_result_id=worldsim["id"]
    )

    assert table["reference_result_id"] == worldsim["id"]
    by_id = {row["id"]: row for row in table["items"]}
    assert by_id[worldsim["id"]]["comparability"] is None
    other = by_id[pushsim["id"]]["comparability"]
    # Kinetics-600 against BAIR robot pushing. The rule-based extractor infers the dataset
    # from the table caption rather than reading it as stated, and an inferred value never
    # decides the level: the pair is comparable only with caveats, and the difference is shown.
    assert other["level"] == "comparable_with_caveats"
    assert other["differing"] == []
    assert "dataset" in other["unconfirmed"]
    assert other["inferred_differences"] == ["dataset"]
    assert other["metric_family"] == "distributional"
    # The baseline row of the same table: nothing differs, but most key conditions are not
    # reported, so the two can be compared only with caveats, and the keys say why.
    same_table = by_id[baseline["id"]]["comparability"]
    assert same_table["level"] == "comparable_with_caveats"
    assert same_table["differing"] == []
    assert same_table["inferred_differences"] == []
    assert "resolution" in same_table["unconfirmed"]
    assert "conditions_unreviewed" in same_table["flags"]


def test_an_unknown_metric_or_reference_is_not_found(corpus: Shelf) -> None:
    base = f"/projects/{corpus.project_id}/results"
    _get(corpus, base, 404, metric_id=str(uuid4()))
    _get(corpus, base, 404, reference_result_id=str(uuid4()))


# --------------------------------------------------------------------------- streaming
def test_a_streamed_question_reports_each_stage_then_the_run(corpus: Shelf) -> None:
    response = corpus.lab.researcher.request(
        "POST",
        f"{corpus.base}/research-runs/stream",
        {"question": "What FVD does WorldSim reach on Kinetics-600?"},
    )

    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/event-stream")
    events = _events(response.text)
    assert [name for name, _ in events] == [
        "started", "retrieved", "drafted", "checked", "counterevidence", "completed",
    ]  # fmt: skip
    started, retrieved, counter = events[0][1], events[1][1], events[4][1]
    assert started["papers_in_scope"] == 3
    assert retrieved["passages"] > 0
    run = events[-1][1]
    assert run["id"] == started["run_id"]
    assert run["status"] == "succeeded"
    assert run["answer"]["citations"]
    # Every supported statement was searched against, found or not (rule C7).
    assert counter["status"] == "completed"
    assert counter["searched"] == len(run["answer"]["statements"])
    assert run["answer"]["counterevidence"]["status"] == "completed"
    history = _get(corpus, f"/projects/{corpus.project_id}/research-runs")["items"]
    assert run["id"] in {item["id"] for item in history}


def test_a_streamed_question_about_an_unknown_project_is_refused_before_streaming(
    corpus: Shelf,
) -> None:
    response = corpus.lab.researcher.request(
        "POST",
        f"{corpus.lab.base}/projects/{uuid4()}/research-runs/stream",
        {"question": "What FVD does WorldSim reach?"},
    )

    assert response.status_code == 404
    assert response.headers["content-type"] == "application/problem+json"
