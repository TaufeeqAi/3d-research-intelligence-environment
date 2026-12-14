"""Workflows D and E end to end: conflict assessments, gap analyses, hypotheses and the
counter-evidence of answers, through the API, and their evaluation by code.

The exit gate of research intelligence: hypotheses disclose their corpus and search scope,
keep their evidence and counter-evidence, carry falsifiable predictions and wait for a
person's review. Conflicts are proposed by rules and decided by a reviewer, with the history
kept. Everything runs in-process with the rule-based extractor and the built-in judge.
"""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import cli
from app.application.evaluation.conflicts import ConflictEvaluation
from app.application.evaluation.hypotheses import HypothesisAudit
from app.core.config import Settings
from app.infrastructure.evaluation.questions import load_pairs
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from tests.integration.conftest import Api, Lab, TestDatabaseSettings, _lab
from tests.integration.test_retrieval import Shelf, run_worker, stock
from tests.support.pdf import CRITIQUE_TITLE, intelligence_papers

QUESTION = "What FVD does WorldSim reach on Kinetics-600?"
PAIRS = Path(__file__).resolve().parents[1] / "data" / "conflict_benchmark"


@pytest.fixture(scope="module")
def corpus(
    client: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> Shelf:
    """Five papers, ingested once. Tests make their own projects from them.

    WorldSim reports FVD on Kinetics-600 (with a baseline row); two other papers report
    different FVD for WorldSim on BAIR robot pushing; PushSim reports FVD on BAIR only; a
    critique says WorldSim's number does not hold on long rollouts.
    """
    lab = _lab(client, owner_engine, "intelligence")
    papers = intelligence_papers()
    return stock(lab, papers, [], lambda: run_worker(client, app_engine, object_root))


def project(corpus: Shelf, *names: str) -> str:
    """A new project of the corpus papers (all of them by default)."""
    lab = corpus.lab
    created = lab.researcher.post(f"{lab.base}/projects", {"name": f"Analysis {uuid4().hex[:6]}"})
    for name in names or tuple(corpus.uploads):
        lab.researcher.put(f"{lab.base}/projects/{created['id']}/papers/{corpus.paper_id(name)}")
    return str(created["id"])


def base(corpus: Shelf, project_id: str) -> str:
    return f"{corpus.lab.base}/projects/{project_id}"


def fvd(corpus: Shelf, project_id: str, paper: str, subject: str = "WorldSim") -> dict[str, Any]:
    """The FVD result a paper reports for a method, as the results table lists it."""
    rows = corpus.lab.viewer.get(f"{base(corpus, project_id)}/results")["items"]
    return next(
        row
        for row in rows
        if row["paper_id"] == corpus.paper_id(paper)
        and row["subject"]
        and row["subject"]["canonical_name"] == subject
    )


def results(*rows: dict[str, Any]) -> dict[str, Any]:
    a, b = rows
    return {
        "side_a": {"type": "result", "id": a["id"]},
        "side_b": {"type": "result", "id": b["id"]},
    }


def patch(api: Api, path: str, body: dict[str, Any], expected: int = 200) -> Any:
    response = api.request("PATCH", path, body)
    assert response.status_code == expected, response.text
    return response.json()


def sides(item: dict[str, Any]) -> set[str]:
    return {item["side_a"]["id"], item["side_b"]["id"]}


# ------------------------------------------------------------------ conflict assessments
def test_discovery_proposes_the_results_that_disagree_once(corpus: Shelf) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/conflicts"
    assert lab.viewer.request("POST", f"{path}/discover").status_code == 403
    assert lab.reviewer.request("POST", f"{path}/discover").status_code == 403

    found = lab.researcher.post(f"{path}/discover", None, 200)

    a, b = fvd(corpus, pid, "bair_a"), fvd(corpus, pid, "bair_b")
    [candidate] = [c for c in found["created"] if sides(c) == {a["id"], b["id"]}]
    assert candidate["origin"] == "system_detected"
    assert candidate["status"] == "candidate"
    assert candidate["conflict_type"] is None
    # The rule-based extractor infers datasets and nobody reviewed the values, so the rules
    # cannot tell a real disagreement from a difference in setting: they say so.
    assert candidate["proposed_type"] == "insufficient_evidence"
    assert {"unreviewed_value", "condition_unknown"} <= {
        e["kind"] for e in candidate["alternative_explanations"]
    }
    assert any(row["key"] == "dataset" for row in candidate["unknown_conditions"])
    assert candidate["analysis"]["rules"] == "conflict-rules-1"
    # Results about different datasets or different methods are never paired.
    k600 = fvd(corpus, pid, "worldsim")
    pushsim = fvd(corpus, pid, "pushsim", "PushSim")
    assert not any(k600["id"] in sides(c) for c in found["created"])
    assert not any(pushsim["id"] in sides(c) for c in found["created"])

    detail = lab.viewer.get(f"{path}/{candidate['id']}")
    assert {e["side"] for e in detail["evidence"]} == {"a", "b"}
    assert all(e["exact_text"] and e["paper_title"] for e in detail["evidence"])
    assert detail["revisions"] == 1

    again = lab.researcher.post(f"{path}/discover", None, 200)
    assert again["created"] == []
    assert again["already_assessed"] == found["pairs_found"]
    listed = lab.viewer.get(f"{path}?origin=system_detected&status=candidate")["items"]
    assert candidate["id"] in {c["id"] for c in listed}


def test_a_reviewer_decides_and_a_revision_keeps_the_decision_in_the_history(
    corpus: Shelf,
) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/conflicts"
    a, b = fvd(corpus, pid, "bair_a"), fvd(corpus, pid, "bair_b")

    opened = lab.researcher.post(path, results(a, b))
    assert opened["origin"] == "human"
    assert opened["side_a"]["id"] == a["id"]  # the order the researcher chose
    reopened = lab.researcher.post(path, results(b, a), 200)
    assert reopened["id"] == opened["id"]

    one = f"{path}/{opened['id']}"
    decision = {"conflict_type": "conditional", "decision": "The papers differ in setting."}
    assert lab.researcher.request("POST", f"{one}/start-review", {}).status_code == 403
    assert lab.reviewer.request("POST", f"{one}/assess", decision).status_code == 409
    review = lab.reviewer.post(
        f"{one}/start-review", {"expected_version": opened["row_version"]}, 200
    )
    assert review["status"] == "under_review"
    stale = {**decision, "expected_version": opened["row_version"]}
    assert lab.reviewer.request("POST", f"{one}/assess", stale).status_code == 409

    decided = lab.reviewer.post(
        f"{one}/assess",
        {**decision, "rationale": "Read both tables.", "expected_version": review["row_version"]},
        200,
    )
    assert decided["status"] == "assessed"
    assert decided["conflict_type"] == "conditional"
    assert decided["proposed_type"] == opened["proposed_type"]  # the proposal is kept apart
    assert decided["decided_by"]
    assert decided["decided_at"]
    # A decision is final.
    assert lab.reviewer.request("POST", f"{one}/dismiss", {"rationale": "No."}).status_code == 409
    assert lab.researcher.request("POST", f"{one}/refresh", {}).status_code == 409

    revised = lab.researcher.post(f"{one}/revise", {})
    assert revised["supersedes_id"] == opened["id"]
    assert revised["status"] == "candidate"
    assert lab.researcher.request("POST", f"{one}/revise", {}).status_code == 409

    history = lab.viewer.get(f"{one}/history")["items"]
    assert [h["id"] for h in history] == [opened["id"], revised["id"]]
    assert history[0]["status"] == "assessed"
    assert history[0]["is_current"] is False
    assert history[0]["decision"] == decided["decision"]
    current = lab.viewer.get(f"{path}?side_id={a['id']}")["items"]
    assert [c["id"] for c in current] == [revised["id"]]
    assert lab.viewer.get(f"{path}/{revised['id']}")["revisions"] == 2

    newest = f"{path}/{revised['id']}"
    assert lab.reviewer.request("POST", f"{newest}/dismiss", {"rationale": "  "}).status_code == 422
    dismissed = lab.reviewer.post(
        f"{newest}/dismiss", {"rationale": "Assessed already; nothing changed."}, 200
    )
    assert dismissed["status"] == "dismissed"
    assert dismissed["decision_rationale"] == "Assessed already; nothing changed."


def test_claims_that_point_opposite_ways_are_left_for_a_person_to_read(corpus: Shelf) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/conflicts"
    body = {"claim_type": "empirical_finding", "epistemic_status": "human_asserted",
            "project_id": pid}  # fmt: skip
    yes = lab.researcher.post(
        f"{lab.base}/claims",
        {**body, "proposition": "WorldSim improves FVD on BAIR Robot Pushing."},
    )
    no = lab.researcher.post(
        f"{lab.base}/claims",
        {**body, "proposition": "WorldSim does not improve FVD on BAIR Robot Pushing."},
    )

    found = lab.researcher.post(f"{path}/discover", None, 200)

    [pair] = [c for c in found["created"] if sides(c) == {yes["id"], no["id"]}]
    assert pair["proposed_type"] == "insufficient_evidence"
    assert set(pair["analysis"]["stances"].values()) == {"positive", "negative"}
    assert pair["analysis"]["shared_subjects"] == ["WorldSim"]
    assert "claims_need_reading" in {e["kind"] for e in pair["alternative_explanations"]}

    result = fvd(corpus, pid, "bair_a")
    mixed = lab.researcher.post(
        path,
        {
            "side_a": {"type": "claim", "id": yes["id"]},
            "side_b": {"type": "result", "id": result["id"]},
        },
    )
    assert mixed["proposed_type"] == "insufficient_evidence"
    assert mixed["alternative_explanations"][0]["kind"] == "claim_against_result"
    drafted = lab.researcher.request(
        "POST",
        f"{base(corpus, pid)}/hypotheses/drafts/from-conflict",
        {"assessment_id": pair["id"]},
    )
    assert drafted.status_code == 422


def test_assessments_stay_inside_their_project_and_tenant(corpus: Shelf, beta: Lab) -> None:
    lab, pid = corpus.lab, project(corpus)
    other = project(corpus, "worldsim")
    a, b = fvd(corpus, pid, "bair_a"), fvd(corpus, pid, "bair_b")
    opened = lab.researcher.post(f"{base(corpus, pid)}/conflicts", results(a, b))

    assert (
        lab.viewer.request("GET", f"{base(corpus, other)}/conflicts/{opened['id']}").status_code
        == 404
    )
    # A result of a paper outside the project cannot be a side.
    outside = lab.researcher.request("POST", f"{base(corpus, other)}/conflicts", results(a, b))
    assert outside.status_code == 404
    same = {"side_a": results(a, b)["side_a"], "side_b": results(a, b)["side_a"]}
    assert lab.researcher.request("POST", f"{base(corpus, pid)}/conflicts", same).status_code == 422
    # Another tenant learns nothing, even with the identifiers.
    assert (
        beta.viewer.request("GET", f"{base(corpus, pid)}/conflicts/{opened['id']}").status_code
        == 404
    )
    assert (
        beta.researcher.request("POST", f"{base(corpus, pid)}/conflicts/discover").status_code
        == 404
    )


# ---------------------------------------------------------------------------- gap analysis
def test_a_gap_analysis_lists_where_to_look_and_what_was_searched(corpus: Shelf) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/gap-analyses"

    run = lab.viewer.post(path, {})

    assert run["status"] == "succeeded"
    outputs = run["outputs"]
    pushsim = next(c for c in outputs["candidates"] if c["subject"] == "PushSim")
    assert pushsim["setting"] == "Kinetics-600"
    assert pushsim["metric"] == "FVD"
    assert pushsim["subject_settings"] == ["BAIR Robot Pushing"]
    assert pushsim["best"]["subject"] == "WorldSim"
    assert pushsim["best"]["value_text"] == "94.1"
    assert pushsim["text_check"]["query"] == "PushSim Kinetics-600"
    assert pushsim["text_check"]["status"] == "no_mention_found"
    # Requirement E2: the scope is stated, and an empty cell is never presented as proof.
    assert outputs["scope"]["papers_in_scope"] == 5
    assert outputs["scope"]["external_sources"] == []
    assert any("not evidence that nobody has done the work" in t for t in outputs["limitations"])
    assert outputs["coverage_record_id"]
    assert run["versions"]["gap_rules"] == "gaps-1"

    assert lab.viewer.get(f"{path}/{run['id']}")["id"] == run["id"]
    assert run["id"] in {r["id"] for r in lab.viewer.get(path)["items"]}
    answer = lab.viewer.post(f"{base(corpus, pid)}/research-runs", {"question": QUESTION})
    assert lab.viewer.request("GET", f"{path}/{answer['id']}").status_code == 404
    research = lab.viewer.get(f"{base(corpus, pid)}/research-runs")["items"]
    assert run["id"] not in {r["id"] for r in research}
    assert lab.viewer.request("POST", path, {"metric_id": str(uuid4())}).status_code == 404


# ------------------------------------------------------------------------------ hypotheses
def test_a_hypothesis_goes_to_review_only_when_it_can_be_falsified_and_a_person_accepts_it(
    corpus: Shelf, owner_engine: Engine
) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/hypotheses"
    statement = {"statement": "PushSim reaches an FVD below 100 on Kinetics-600."}
    assert lab.viewer.request("POST", path, statement).status_code == 403

    created = lab.researcher.post(path, statement)
    assert created["status"] == "draft"
    assert created["origin"] == "human"
    assert {m["key"] for m in created["missing_for_review"]} == {
        "null_hypothesis", "predicted_observation", "falsification_criterion",
        "coverage_record", "counterevidence_search",
    }  # fmt: skip
    one = f"{path}/{created['id']}"
    assert lab.researcher.request("POST", f"{one}/submit", {}).status_code == 409
    refused = lab.researcher.request("POST", f"{one}/propose", {})
    assert refused.status_code == 422
    assert "null hypothesis" in refused.json()["detail"]

    patch(lab.researcher, one, {"null_hypothesis": "PushSim's FVD on Kinetics-600 is 100 or more.",
                                "expected_version": created["row_version"]})  # fmt: skip
    lab.researcher.post(f"{one}/propose", {}, 200)
    missing = lab.researcher.request("POST", f"{one}/submit", {})
    assert missing.status_code == 422
    assert "a predicted observation" in missing.json()["detail"]
    assert "a search for counter-evidence" in missing.json()["detail"]

    patch(lab.researcher, one, {"predicted_observation": "PushSim reaches an FVD below 100."})
    lab.researcher.post(
        f"{one}/criteria",
        {"observable_outcome": "FVD of PushSim on Kinetics-600",
         "decision_rule": "Rejected if the FVD is 100 or more."},
        200,
    )  # fmt: skip
    worldsim = fvd(corpus, pid, "worldsim")
    planned = lab.researcher.post(
        f"{one}/proposals",
        {
            "design_summary": "Evaluate PushSim on Kinetics-600 as WorldSim was evaluated.",
            "datasets": [{"name": "Kinetics-600"}],
            "metrics": [{"name": "FVD", "protocol": "16 frames, I3D features"}],
            "controls": ["The context frames of the WorldSim evaluation."],
            "seeds": [0, 1, 2],
            "planned_conditions": [
                {"key": "dataset", "value_text": "Kinetics-600"},
                {"key": "resolution", "value_text": "64x64"},
            ],
            "baselines": [
                {"entity_id": worldsim["subject"]["id"], "reported_result_id": worldsim["id"]}
            ],
        },
        200,
    )
    [proposal] = planned["proposals"]
    assert {c["key"]: c["value_source"] for c in proposal["planned_conditions"]} == {
        "dataset": "planned", "resolution": "planned",
    }  # fmt: skip
    [baseline] = proposal["baselines"]
    assert baseline["entity_name"] == "WorldSim"
    # Requirement E3: the plan states the dataset, the baseline's is only inferred.
    assert baseline["comparability"] == "comparable_with_caveats"
    assert baseline["comparison"]["same_metric"] is True
    assert "dataset" in baseline["comparison"]["unconfirmed"]

    searched = lab.researcher.post(f"{one}/counterevidence-search", {}, 200)
    assert searched["counterevidence_searched_at"]
    assert searched["coverage"]["papers_considered"] == 5
    assert searched["coverage"]["limitations"].startswith("Only the indexed papers of this project")
    assert searched["missing_for_review"] == []
    # A new prediction is not covered by the old search.
    changed = patch(lab.researcher, one, {"predicted_observation": "PushSim reaches below 95."})
    assert changed["counterevidence_searched_at"] is None
    assert [m["key"] for m in changed["missing_for_review"]] == [
        "coverage_record", "counterevidence_search",
    ]  # fmt: skip
    lab.researcher.post(f"{one}/counterevidence-search", {}, 200)

    submitted = lab.researcher.post(f"{one}/submit", {}, 200)
    assert submitted["status"] == "under_review"
    patch(lab.researcher, one, {"statement": "Changed under review."}, 409)
    criterion = {"observable_outcome": "x", "decision_rule": "y"}
    assert lab.researcher.request("POST", f"{one}/criteria", criterion).status_code == 409
    assert (
        lab.researcher.request("POST", f"{one}/review", {"decision": "approved"}).status_code == 403
    )
    no_reason = {"decision": "changes_requested"}
    assert lab.reviewer.request("POST", f"{one}/review", no_reason).status_code == 422

    back = lab.reviewer.post(
        f"{one}/review",
        {"decision": "changes_requested", "rationale": "Name the I3D weights."},
        200,
    )
    assert back["status"] == "proposed"
    lab.researcher.post(f"{one}/submit", {}, 200)
    accepted = lab.reviewer.post(f"{one}/review", {"decision": "approved"}, 200)
    assert accepted["status"] == "accepted"
    assert [r["decision"] for r in accepted["reviews"]] == ["changes_requested", "approved"]

    assert lab.reviewer.request("POST", f"{one}/archive", {}).status_code == 403
    archived = lab.researcher.post(f"{one}/archive", {}, 200)
    assert archived["status"] == "archived"
    criterion_id = accepted["criteria"][0]["id"]
    assert lab.researcher.request("DELETE", f"{one}/criteria/{criterion_id}").status_code == 409
    assert created["id"] in {h["id"] for h in lab.viewer.get(f"{path}?status=archived")["items"]}
    with owner_engine.connect() as connection:
        actions = (
            connection.execute(
                text("SELECT action FROM audit_events WHERE object_id = :id ORDER BY created_at"),
                {"id": created["id"]},
            )
            .scalars()
            .all()
        )
    assert actions.count("hypothesis.reviewed") == 2
    assert "hypothesis.counterevidence_searched" in actions


def test_a_hypothesis_drafted_from_a_gap_is_complete_and_waits_for_a_person(
    corpus: Shelf,
) -> None:
    lab, pid = corpus.lab, project(corpus)
    run = lab.viewer.post(f"{base(corpus, pid)}/gap-analyses", {})
    pushsim = next(c for c in run["outputs"]["candidates"] if c["subject"] == "PushSim")
    path = f"{base(corpus, pid)}/hypotheses/drafts/from-gap"
    body = {"gap_run_id": run["id"], "candidate_index": pushsim["index"]}
    assert lab.viewer.request("POST", path, body).status_code == 403

    draft = lab.researcher.post(path, body)

    # Requirement E4: drafted by the system, waiting for a person.
    assert draft["status"] == "proposed"
    assert draft["origin"] == "system_generated"
    assert draft["generating_run_id"]
    assert draft["basis"]["kind"] == "gap"
    assert draft["basis"]["gap_run_id"] == run["id"]
    assert "94.1" in draft["predicted_observation"]
    assert draft["null_hypothesis"]
    assert draft["criteria"]
    [proposal] = draft["proposals"]
    assert "WorldSim" in {b["entity_name"] for b in proposal["baselines"]}
    assert all(b["comparability"] for b in proposal["baselines"])
    assert "support" in {e["evidence_role"] for e in draft["evidence"]}
    # The exit gate: the scope searched and the counter-evidence found are kept with it.
    assert draft["coverage"]["papers_considered"] == 5
    assert draft["counterevidence_searched_at"]
    counter = [e for e in draft["evidence"] if (e["note"] or "").startswith("Counter-evidence")]
    assert counter, "the critique qualifies the WorldSim number the draft predicts against"
    assert counter[0]["paper_title"] == CRITIQUE_TITLE
    assert counter[0]["evidence_role"] == "context"
    assert draft["missing_for_review"] == []

    stale = {**body, "candidate_index": 999}
    assert lab.researcher.request("POST", path, stale).status_code == 404
    one = f"{base(corpus, pid)}/hypotheses/{draft['id']}"
    lab.researcher.post(f"{one}/submit", {}, 200)
    accepted = lab.reviewer.post(f"{one}/review", {"decision": "approved"}, 200)
    assert accepted["status"] == "accepted"


def test_a_conflict_draft_is_refused_when_no_stated_condition_could_explain_it(
    corpus: Shelf,
) -> None:
    lab, pid = corpus.lab, project(corpus)
    a, b = fvd(corpus, pid, "bair_a"), fvd(corpus, pid, "bair_b")
    opened = lab.researcher.post(f"{base(corpus, pid)}/conflicts", results(a, b))
    path = f"{base(corpus, pid)}/hypotheses/drafts/from-conflict"

    refused = lab.researcher.request("POST", path, {"assessment_id": opened["id"]})

    # Both papers give the same inferred dataset and nothing else: no reason to explain.
    assert refused.status_code == 422
    assert "no condition stated by either paper" in refused.json()["detail"]
    assert lab.researcher.request("POST", path, {"assessment_id": str(uuid4())}).status_code == 404


def test_hypotheses_stay_inside_their_project_and_tenant(corpus: Shelf, beta: Lab) -> None:
    lab, pid = corpus.lab, project(corpus)
    other = project(corpus, "worldsim")
    created = lab.researcher.post(f"{base(corpus, pid)}/hypotheses", {"statement": "A claim."})
    one = f"{base(corpus, pid)}/hypotheses/{created['id']}"

    assert (
        lab.viewer.request("GET", f"{base(corpus, other)}/hypotheses/{created['id']}").status_code
        == 404
    )
    assert beta.viewer.request("GET", one).status_code == 404
    two_targets = {"evidence_role": "support", "claim_id": str(uuid4()), "result_id": str(uuid4())}
    assert lab.researcher.request("POST", f"{one}/evidence", two_targets).status_code == 422
    unknown = {"evidence_role": "support", "result_id": str(uuid4())}
    assert lab.researcher.request("POST", f"{one}/evidence", unknown).status_code == 404
    assert lab.researcher.request("PATCH", one, {"status": "accepted"}).status_code == 422

    result = fvd(corpus, pid, "bair_a")
    linked = lab.researcher.post(
        f"{one}/evidence", {"evidence_role": "support", "result_id": result["id"]}, 200
    )
    [item] = linked["evidence"]
    assert item["label"].startswith("WorldSim: FVD 120.0")
    again = lab.researcher.post(
        f"{one}/evidence", {"evidence_role": "support", "result_id": result["id"]}, 200
    )
    assert len(again["evidence"]) == 1  # linking twice adds nothing
    removed = lab.researcher.request("DELETE", f"{one}/evidence/{item['id']}")
    assert removed.status_code == 200
    assert removed.json()["evidence"] == []


# ------------------------------------------------------------------------- answers (C4/C7)
def test_an_answer_reports_counterevidence_or_none_found_in_the_searched_scope(
    corpus: Shelf,
) -> None:
    lab, pid = corpus.lab, project(corpus)

    run = lab.researcher.post(f"{base(corpus, pid)}/research-runs", {"question": QUESTION})

    answer = run["answer"]
    assert answer["statements"]
    counter = answer["counterevidence"]
    assert counter["status"] == "completed"
    assert counter["judge"]["provider"] == "builtin"
    assert counter["papers_searched"] == 5
    assert len(counter["searches"]) == len(answer["statements"])
    for search in counter["searches"]:
        assert search["status"] in ("found", "none_found")
        if search["status"] == "none_found":
            assert search["note"] == "None found in the searched scope."
    found = [f for s in counter["searches"] for f in s["findings"]]
    assert found, "the critique qualifies what the answer states"
    finding = found[0]
    assert finding["paper_title"] == CRITIQUE_TITLE
    assert finding["relation"] == "qualifies"
    assert "However" in finding["exact_text"]
    assert finding["span_id"] not in {c["span_id"] for c in answer["citations"]}
    span = lab.viewer.get(f"{lab.base}/spans/{finding['span_id']}")
    assert span["exact_text"] == finding["exact_text"]
    limitations = answer["coverage"]["limitations"]
    assert any(t.startswith("Counter-evidence was searched") for t in limitations)
    assert not any(t.startswith("No search for counter-evidence") for t in limitations)


def test_changing_a_part_of_a_hypothesis_moves_its_version_on(corpus: Shelf) -> None:
    lab, pid = corpus.lab, project(corpus)
    path = f"{base(corpus, pid)}/hypotheses"
    created = lab.researcher.post(path, {"statement": "PushSim transfers to Kinetics-600."})
    one = f"{path}/{created['id']}"
    criterion = {
        "observable_outcome": "The FVD of PushSim on Kinetics-600.",
        "decision_rule": "Rejected if the FVD is above 94.1.",
    }
    first = created["row_version"]

    added = lab.researcher.post(f"{one}/criteria", {**criterion, "expected_version": first}, 200)

    # A part is part of the hypothesis: its version moves on, and a page that still shows
    # the old one can change neither the parts nor the text.
    assert added["row_version"] > first
    stale = {**criterion, "expected_version": first}
    assert lab.researcher.request("POST", f"{one}/criteria", stale).status_code == 409
    assert (
        lab.researcher.request(
            "PATCH", one, {"statement": "X.", "expected_version": first}
        ).status_code
        == 409
    )
    [item] = added["criteria"]
    remove = f"{one}/criteria/{item['id']}?expected_version="
    assert lab.researcher.request("DELETE", f"{remove}{first}").status_code == 409
    removed = lab.researcher.request("DELETE", f"{remove}{added['row_version']}")
    assert removed.status_code == 200, removed.text
    assert removed.json()["criteria"] == []
    assert removed.json()["row_version"] > added["row_version"]
    # Without a version the change applies to whatever is current, and still moves it on.
    again = lab.researcher.post(f"{one}/criteria", criterion, 200)
    assert again["row_version"] > removed.json()["row_version"]


def test_a_projects_claims_include_those_of_its_papers_on_request(corpus: Shelf) -> None:
    lab, pid = corpus.lab, project(corpus, "bair_a", "bair_b")
    own = lab.researcher.post(
        f"{lab.base}/claims",
        {"claim_type": "empirical_finding", "epistemic_status": "human_asserted",
         "project_id": pid, "proposition": "WorldSim keeps its FVD on long rollouts."},
    )  # fmt: skip
    url = f"{lab.base}/claims?project_id={pid}"

    asserted = lab.viewer.get(url)["items"]
    in_scope = lab.viewer.get(f"{url}&include_papers=true")["items"]

    assert [claim["id"] for claim in asserted] == [own["id"]]
    from_papers = [claim for claim in in_scope if claim["id"] != own["id"]]
    assert own["id"] in {claim["id"] for claim in in_scope}
    assert from_papers
    assert all(claim["paper_version_id"] for claim in from_papers)
    assert any("120.0" in claim["proposition"] for claim in from_papers)
    # Only the project's papers: PushSim's paper is in the library but not in the project.
    assert not any("88.2" in claim["proposition"] for claim in in_scope)
    second = lab.viewer.get(f"{url}&include_papers=true&limit=1&offset=1")["items"]
    assert [claim["id"] for claim in second] == [claim["id"] for claim in in_scope][1:2]
    assert lab.viewer.request("GET", f"{lab.base}/claims?include_papers=true").status_code == 422
    elsewhere = f"{lab.base}/claims?project_id={uuid4()}&include_papers=true"
    assert lab.viewer.request("GET", elsewhere).status_code == 404


# ------------------------------------------------------------------------------ evaluation
def _rate(metric: dict[str, Any]) -> tuple[int, int]:
    return metric["numerator"], metric["denominator"]


def test_conflict_detection_is_scored_against_the_fixture_pairs(
    corpus: Shelf, app_engine: Engine, owner_engine: Engine
) -> None:
    lab, pid = corpus.lab, project(corpus)
    evaluation = ConflictEvaluation(PostgresUnitOfWorkFactory(app_engine), resamples=100)

    run = evaluation.run(
        lab.tenant_id, lab.workspace_id, UUID(pid), load_pairs(PAIRS), benchmark="fixture"
    )

    outputs = run.outputs
    assert outputs is not None
    assert run.suite == "conflict-detection"
    assert run.versions == {"conflict_rules": "conflict-rules-1"}
    assert (outputs["pairs_scored"], outputs["pairs_aligned"], outputs["gold_conflicts"]) == (
        6,
        3,
        4,
    )
    metrics = outputs["metrics"]
    # The one pair the rules flag is the disagreement of CP-9001: no false contradiction.
    assert _rate(metrics["conflict_precision"]) == (1, 1)
    assert outputs["detection"]["flagged_outside_gold"] == 0
    # Missed: a different dataset (never paired by design), and two sides that are not found.
    assert _rate(metrics["conflict_recall"]) == (1, 4)
    # The rules cannot confirm CP-9001 from unreviewed values; they say so instead of guessing.
    assert _rate(metrics["conflict_type_accuracy"]) == (2, 3)
    assert outputs["confusion"] == {
        "different_scope": {"different_scope": 1},
        "direct_empirical": {"insufficient_evidence": 1},
        "no_conflict": {"no_conflict": 1},
    }
    assert metrics["condition_comparison_accuracy"]["estimate"]["mean"] == pytest.approx(
        2 / 3, abs=1e-4
    )
    assert {(row["pair_id"], row["reason"]) for row in outputs["unaligned"]} == {
        ("CP-9004", "no current claim of the paper version states this text"),
        ("CP-9005", "no current result of the paper version has this metric and value"),
        ("CP-9006", "paper version not in this project"),
    }
    # Evaluating writes nothing to the project: discovery stays a person's action.
    assert lab.viewer.get(f"{base(corpus, pid)}/conflicts")["items"] == []
    with owner_engine.begin() as connection:
        suite = connection.execute(
            text("SELECT suite FROM evaluation_runs WHERE id = :id"), {"id": run.id}
        ).scalar_one()
    assert suite == "conflict-detection"


def test_the_hypothesis_audit_gates_on_what_the_system_drafted(
    corpus: Shelf, app_engine: Engine
) -> None:
    lab, pid = corpus.lab, project(corpus)
    gap = lab.viewer.post(f"{base(corpus, pid)}/gap-analyses", {})
    pushsim = next(c for c in gap["outputs"]["candidates"] if c["subject"] == "PushSim")
    drafts = f"{base(corpus, pid)}/hypotheses/drafts/from-gap"
    drafted = lab.researcher.post(
        drafts, {"gap_run_id": gap["id"], "candidate_index": pushsim["index"]}
    )
    lab.researcher.post(f"{base(corpus, pid)}/hypotheses", {"statement": "A guess."})
    audit = HypothesisAudit(PostgresUnitOfWorkFactory(app_engine), resamples=100)

    complete = audit.run(lab.tenant_id, lab.workspace_id, UUID(pid)).outputs

    assert complete is not None
    assert (complete["generated_hypotheses"], complete["researcher_hypotheses"]) == (1, 1)
    assert _rate(complete["metrics"]["structural_validity"]) == (1, 1)
    assert complete["metrics"]["structural_validity"]["meets_target"] is True
    assert _rate(complete["metrics"]["coverage_disclosure"]) == (2, 2)  # the gap and the draft
    assert complete["metrics"]["coverage_disclosure"]["meets_target"] is True
    # The researcher's unfinished draft is reported and never gates.
    assert _rate(complete["slices"]["researcher_hypotheses"]) == (0, 1)
    assert complete["draft_runs"] == {"succeeded": 1}

    # A person rewrites the statement: the search no longer covers it, and the audit says so.
    one = f"{base(corpus, pid)}/hypotheses/{drafted['id']}"
    patch(
        lab.researcher,
        one,
        {"statement": "PushSim beats WorldSim.", "expected_version": drafted["row_version"]},
    )
    edited = audit.run(lab.tenant_id, lab.workspace_id, UUID(pid)).outputs

    assert edited is not None
    assert _rate(edited["metrics"]["structural_validity"]) == (0, 1)
    assert edited["metrics"]["structural_validity"]["meets_target"] is False
    assert edited["requirement_failures"]["coverage_record"] == 1
    assert edited["requirement_failures"]["counterevidence_search"] == 1
    assert [item["hypothesis_id"] for item in edited["invalid"]] == [drafted["id"]]


def test_the_evaluation_commands_need_no_search_index(
    corpus: Shelf,
    test_database: TestDatabaseSettings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
) -> None:
    lab, pid = corpus.lab, project(corpus, "bair_a", "bair_b")
    assert test_database.app_database_url is not None
    # The in-memory index setting would refuse a command that searches; these do not search.
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=test_database.app_database_url,
        vector_backend="memory",
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    scope = ["--tenant-id", str(lab.tenant_id), "--workspace-id", str(lab.workspace_id),
             "--project-id", pid]  # fmt: skip
    report = tmp_path / "conflicts.json"

    assert (
        cli.main(["evaluate-conflicts", *scope, "--pairs", str(PAIRS), "--output", str(report)])
        == 0
    )
    summary = json.loads(capsys.readouterr().out)
    assert summary["suite"] == "conflict-detection"
    assert summary["pairs_scored"] == 6
    assert summary["metrics"]["conflict_precision"]["numerator"] == 1
    written = json.loads(report.read_text("utf-8"))
    assert written["evaluation_run_id"] == summary["evaluation_run_id"]
    assert written["inputs"]["benchmark"] == "conflict_benchmark"
    assert len(written["outputs"]["pairs"]) == 6

    assert cli.main(["evaluate-hypotheses", *scope]) == 0
    audit = json.loads(capsys.readouterr().out)
    assert audit["suite"] == "hypothesis-structure"
    assert audit["metrics"]["structural_validity"]["denominator"] == 0

    empty = tmp_path / "empty"
    empty.mkdir()
    assert cli.main(["evaluate-conflicts", *scope, "--pairs", str(empty)]) == 1
    assert "no contradiction pair files" in capsys.readouterr().err
    assert cli.main(["evaluate-conflicts", *scope, "--pairs", str(tmp_path)]) == 1
    assert "conflicts.json is not a valid gold contradiction pair" in capsys.readouterr().err
    missing = ["--tenant-id", str(lab.tenant_id), "--workspace-id", str(lab.workspace_id),
               "--project-id", str(uuid4())]  # fmt: skip
    assert cli.main(["evaluate-hypotheses", *missing]) == 1
    assert "project" in capsys.readouterr().err
