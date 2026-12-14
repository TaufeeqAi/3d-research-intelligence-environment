"""Structural validity and coverage disclosure of hypotheses (Metric Definitions §9)."""

from dataclasses import replace
from datetime import UTC, datetime
from uuid import uuid4

from app.domain.analysis.models import CoverageRecord, Hypothesis
from app.domain.evaluation.hypothesis_metrics import (
    check_gap_analysis,
    check_hypothesis,
    report,
)
from app.domain.vocabulary import HypothesisOrigin, HypothesisStatus

NOW = datetime.now(UTC)


def coverage(
    limitations: str = "Only the indexed papers of this project were searched.",
) -> CoverageRecord:
    return CoverageRecord(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        corpus_snapshot_id="snapshot",
        queries=("PushSim Kinetics-600",),
        retrieval_modes=("keyword",),
        external_sources=(),
        papers_considered=5,
        limitations=limitations,
        created_at=NOW,
        created_by=None,
    )


def hypothesis(**fields: object) -> Hypothesis:
    record = coverage()
    complete = Hypothesis(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        origin=HypothesisOrigin.SYSTEM_GENERATED,
        generating_run_id=uuid4(),
        statement="PushSim reaches an FVD below 94.1 on Kinetics-600.",
        motivation=None,
        null_hypothesis="PushSim's FVD on Kinetics-600 is not lower than 94.1.",
        null_not_applicable_reason=None,
        assumptions=(),
        predicted_observation="An FVD below 94.1.",
        coverage_record_id=record.id,
        counterevidence_searched_at=NOW,
        feasibility={},
        basis={},
        status=HypothesisStatus.PROPOSED,
        created_at=NOW,
        created_by=None,
    )
    return replace(complete, **fields)  # type: ignore[arg-type]


def test_a_complete_generated_hypothesis_is_valid_and_discloses_its_scope() -> None:
    check = check_hypothesis(hypothesis(), 1, coverage())

    assert check.valid
    assert check.generated
    assert check.scope_disclosed


def test_every_missing_requirement_is_named_in_review_order() -> None:
    bare = hypothesis(
        null_hypothesis=None,
        predicted_observation=None,
        coverage_record_id=None,
        counterevidence_searched_at=None,
    )

    check = check_hypothesis(bare, 0, None)

    assert check.missing == (
        "null_hypothesis",
        "predicted_observation",
        "falsification_criterion",
        "coverage_record",
        "counterevidence_search",
    )
    assert not check.scope_disclosed
    reasoned = hypothesis(null_hypothesis=None, null_not_applicable_reason="An existence claim.")
    assert check_hypothesis(reasoned, 1, coverage()).valid


def test_a_coverage_id_that_resolves_to_nothing_is_no_coverage_record() -> None:
    check = check_hypothesis(hypothesis(), 1, None)

    assert check.missing == ("coverage_record",)
    assert not check_hypothesis(hypothesis(), 1, coverage("   ")).scope_disclosed


def test_a_gap_analysis_discloses_its_scope_only_with_its_coverage_record() -> None:
    run, record = uuid4(), coverage()
    outputs = {"coverage_record_id": str(record.id), "scope": {"papers_in_scope": 5}}

    assert check_gap_analysis(run, outputs, record).scope_disclosed
    assert check_gap_analysis(run, {}, None).reason == "the analysis records no coverage"
    assert check_gap_analysis(run, outputs, None).reason == (
        "the coverage record it names does not exist"
    )
    assert check_gap_analysis(run, {**outputs, "scope": None}, record).reason == (
        "the output does not state the searched scope"
    )


def test_the_report_gates_on_generated_hypotheses_and_never_on_a_researcher_draft() -> None:
    valid = check_hypothesis(hypothesis(), 2, coverage())
    edited = check_hypothesis(
        hypothesis(coverage_record_id=None, counterevidence_searched_at=None), 1, None
    )
    draft = check_hypothesis(
        hypothesis(
            origin=HypothesisOrigin.HUMAN, status=HypothesisStatus.DRAFT, null_hypothesis=None
        ),
        0,
        None,
    )
    gap = check_gap_analysis(
        uuid4(), {"coverage_record_id": str(uuid4()), "scope": {"papers": 5}}, coverage()
    )

    outputs = report([valid, edited, draft], [gap], draft_runs={"failed": 1, "succeeded": 2})

    structural = outputs["metrics"]["structural_validity"]
    assert (structural["numerator"], structural["denominator"]) == (1, 2)
    assert structural["target"] == 1.0
    assert structural["meets_target"] is False
    disclosure = outputs["metrics"]["coverage_disclosure"]
    assert (disclosure["numerator"], disclosure["denominator"]) == (2, 3)
    assert outputs["requirement_failures"] == {
        "null_hypothesis": 0,
        "predicted_observation": 0,
        "falsification_criterion": 0,
        "coverage_record": 1,
        "counterevidence_search": 1,
    }
    assert outputs["slices"]["researcher_hypotheses"]["denominator"] == 1
    assert outputs["slices"]["structural_validity_by_status"] == {
        "proposed": {"hypotheses": 2, "valid": 1}
    }
    assert outputs["draft_runs"] == {"failed": 1, "succeeded": 2}
    assert [item["hypothesis_id"] for item in outputs["invalid"]] == [str(edited.hypothesis_id)]


def test_nothing_generated_has_no_estimate_and_no_verdict() -> None:
    outputs = report([], [])

    structural = outputs["metrics"]["structural_validity"]
    assert structural["denominator"] == 0
    assert structural["estimate"] is None
    assert structural["meets_target"] is None
