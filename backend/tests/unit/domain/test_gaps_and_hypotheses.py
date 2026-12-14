"""Candidate gaps (``gaps-1``), what a hypothesis needs before review, and template drafts.

A gap is a place to look, never proof that nobody did the work (requirement E2); a hypothesis
goes to review only when it can be falsified (E1), and a drafted one invents nothing.
"""

from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.domain.analysis.conflicts import ResultSide, SideCondition, analyse
from app.domain.analysis.gaps import Observation, find_gaps, gap_limitations, setting_key
from app.domain.analysis.hypotheses import (
    TRANSITIONS,
    can_move,
    draft_from_conflict,
    draft_from_gap,
    missing_for_review,
)
from app.domain.analysis.models import Hypothesis
from app.domain.common.errors import InvalidInputError
from app.domain.vocabulary import (
    ConditionValueSource,
    HypothesisOrigin,
    HypothesisStatus,
    MetricDirection,
    ReviewStatus,
    ValueOrigin,
)

FVD = uuid4()
PSNR = uuid4()
WORLDSIM, PUSHSIM, DREAMFLOW = uuid4(), uuid4(), uuid4()
NAMES = {WORLDSIM: "WorldSim", PUSHSIM: "PushSim", DREAMFLOW: "DreamFlow"}


def seen(
    subject: UUID, dataset: str, value: str, metric: UUID = FVD, name: str = "FVD"
) -> Observation:
    return Observation(
        result_id=uuid4(),
        paper_id=uuid4(),
        subject_id=subject,
        subject_name=NAMES[subject],
        setting=setting_key(dataset),
        setting_label=dataset,
        metric_id=metric,
        metric_name=name,
        value_text=value,
        value_numeric=Decimal(value),
        direction=MetricDirection.LOWER_IS_BETTER,
    )


# ----------------------------------------------------------------------------------- gaps
def test_a_method_silent_on_a_dataset_where_others_report_its_metric_is_a_candidate() -> None:
    rows = [
        seen(WORLDSIM, "Kinetics-600", "94.1"),
        seen(WORLDSIM, "BAIR", "120.0"),
        seen(PUSHSIM, "BAIR", "88.2"),
        seen(DREAMFLOW, "Kinetics-600", "101.3"),
    ]

    coverage = find_gaps(rows)

    found = {(g.subject_name, g.setting_label) for g in coverage.candidates}
    assert found == {("PushSim", "Kinetics-600"), ("DreamFlow", "BAIR")}
    pushsim = next(g for g in coverage.candidates if g.subject_name == "PushSim")
    assert pushsim.subject_settings == ("BAIR",)
    assert pushsim.other_subjects == ("DreamFlow", "WorldSim")
    assert pushsim.best is not None
    assert pushsim.best.value_text == "94.1"
    assert coverage.counts()["filled_cells"] == 4
    assert not coverage.truncated


def test_no_candidate_without_another_method_on_the_dataset_or_the_metric_elsewhere() -> None:
    # Everyone reports on the one dataset there is: no empty cell.
    lonely = [seen(WORLDSIM, "Kinetics-600", "94.1"), seen(PUSHSIM, "Kinetics-600", "88.2")]
    other_metrics = [
        seen(WORLDSIM, "Kinetics-600", "94.1"),
        seen(PUSHSIM, "BAIR", "28.1", PSNR, "PSNR"),
        seen(PUSHSIM, "Kinetics-600", "25.0", PSNR, "PSNR"),
    ]
    assert find_gaps(lonely).candidates == ()
    assert find_gaps(other_metrics).candidates == ()


def test_gaps_can_be_restricted_to_one_metric_and_are_capped() -> None:
    rows = [
        seen(WORLDSIM, "Kinetics-600", "94.1"),
        seen(PUSHSIM, "BAIR", "88.2"),
        seen(DREAMFLOW, "BAIR", "90.0"),
        seen(DREAMFLOW, "Kinetics-600", "99.0"),
        seen(WORLDSIM, "UCF-101", "25.0", PSNR, "PSNR"),
        seen(PUSHSIM, "Moving MNIST", "27.0", PSNR, "PSNR"),
    ]
    psnr = find_gaps(rows, metric_id=PSNR)
    assert psnr.candidates
    assert all(g.metric_id == PSNR for g in psnr.candidates)
    assert psnr.metrics == 1
    capped = find_gaps(rows, limit=1)
    assert len(capped.candidates) == 1
    assert capped.truncated


def test_the_limitations_say_what_was_searched_and_that_a_gap_is_not_proof() -> None:
    text = gap_limitations(12, metric="FVD")
    assert "12 indexed papers" in text
    assert "for FVD" in text
    assert "not evidence that nobody has done the work" in text


# ----------------------------------------------------------------------------- lifecycle
def hypothesis(**fields: object) -> Hypothesis:
    base = Hypothesis(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        project_id=uuid4(),
        origin=HypothesisOrigin.HUMAN,
        generating_run_id=None,
        statement="PushSim transfers to Kinetics-600.",
        motivation=None,
        null_hypothesis=None,
        null_not_applicable_reason=None,
        assumptions=(),
        predicted_observation=None,
        coverage_record_id=None,
        counterevidence_searched_at=None,
        feasibility={},
        basis={},
        status=HypothesisStatus.PROPOSED,
        created_at=datetime.now(UTC),
        created_by=None,
    )
    return replace(base, **fields)  # type: ignore[arg-type]


def test_review_lists_everything_a_hypothesis_still_lacks() -> None:
    assert missing_for_review(hypothesis(), criteria=0) == [
        "null_hypothesis",
        "predicted_observation",
        "falsification_criterion",
        "coverage_record",
        "counterevidence_search",
    ]
    ready = hypothesis(
        null_not_applicable_reason="An exploratory claim.",
        predicted_observation="FVD below 100.",
        coverage_record_id=uuid4(),
        counterevidence_searched_at=datetime.now(UTC),
    )
    assert missing_for_review(ready, criteria=1) == []


def test_the_lifecycle_never_skips_review_or_leaves_a_decision() -> None:
    assert can_move(HypothesisStatus.UNDER_REVIEW, HypothesisStatus.ACCEPTED)
    assert can_move(HypothesisStatus.UNDER_REVIEW, HypothesisStatus.PROPOSED)
    assert not can_move(HypothesisStatus.PROPOSED, HypothesisStatus.ACCEPTED)
    assert not can_move(HypothesisStatus.DRAFT, HypothesisStatus.UNDER_REVIEW)
    assert not can_move(HypothesisStatus.ACCEPTED, HypothesisStatus.PROPOSED)
    assert all(target is not HypothesisStatus.DRAFT for _, target in TRANSITIONS)
    assert not any(source is HypothesisStatus.ARCHIVED for source, _ in TRANSITIONS)


# -------------------------------------------------------------------------------- drafts
def side(
    subject: UUID,
    dataset: str,
    value: str,
    *,
    title: str = "A paper",
    extra: tuple[SideCondition, ...] = (),
) -> ResultSide:
    return ResultSide(
        result_id=uuid4(),
        paper_id=uuid4(),
        paper_title=title,
        paper_version_id=uuid4(),
        version_label="v1",
        metric_id=FVD,
        metric_name="FVD",
        subject_id=subject,
        subject_name=NAMES[subject],
        value_text=value,
        value_numeric=Decimal(value),
        unit=None,
        direction=MetricDirection.LOWER_IS_BETTER,
        value_origin=ValueOrigin.OWN_MEASUREMENT,
        review_status=ReviewStatus.PROPOSED,
        conditions_accepted=False,
        conditions=(
            SideCondition("dataset", dataset, None, ConditionValueSource.STATED, uuid4()),
            *extra,
        ),
        evidence_span_ids=(uuid4(),),
    )


def test_a_gap_draft_predicts_against_the_best_reported_number_and_invents_nothing() -> None:
    best = side(WORLDSIM, "Kinetics-600", "94.1", title="WorldSim")
    own = side(PUSHSIM, "BAIR", "88.2", title="PushSim")
    rows = [
        seen(WORLDSIM, "Kinetics-600", "94.1"),
        seen(PUSHSIM, "BAIR", "88.2"),
        seen(WORLDSIM, "BAIR", "120.0"),
    ]
    [gap] = [g for g in find_gaps(rows).candidates if g.subject_name == "PushSim"]

    draft = draft_from_gap(gap, best=best, own=[own], baselines=[best], papers_searched=3)

    assert "PushSim" in draft.statement
    assert "Kinetics-600" in draft.statement
    assert "94.1" in draft.predicted_observation
    assert "higher than 94.1" in draft.null_hypothesis  # FVD: lower is better
    assert draft.criteria
    assert all(outcome and rule for outcome, rule in draft.criteria)
    assert draft.experiment.baseline_results == (best.result_id,)
    assert draft.experiment.datasets == ({"name": "Kinetics-600", "version": None},)
    assert {e.result_id for e in draft.evidence} == {own.result_id, best.result_id}
    assert draft.basis["kind"] == "gap"
    assert "3 papers searched" in draft.motivation


def test_no_gap_draft_without_a_number_to_predict_against() -> None:
    rows = [seen(WORLDSIM, "Kinetics-600", "94.1"), seen(PUSHSIM, "BAIR", "88.2"),
            seen(WORLDSIM, "BAIR", "120.0")]  # fmt: skip
    [gap] = [g for g in find_gaps(rows).candidates if g.subject_name == "PushSim"]
    with pytest.raises(InvalidInputError):
        draft_from_gap(gap, best=None, own=[], baselines=[], papers_searched=3)


def test_a_conflict_draft_names_the_condition_that_could_explain_the_pair() -> None:
    small = SideCondition("resolution", "64x64", None, ConditionValueSource.STATED, uuid4())
    large = SideCondition("resolution", "128x128", None, ConditionValueSource.STATED, uuid4())
    a = side(WORLDSIM, "BAIR", "88.2", title="Paper A", extra=(small,))
    b = side(WORLDSIM, "BAIR", "131.5", title="Paper B", extra=(large,))
    analysis = analyse(a, b)
    assert analysis.proposed_type.value == "conditional"

    draft = draft_from_conflict(a, b, analysis, assessment_id=uuid4())

    assert "resolution" in draft.statement
    assert "64x64" in draft.predicted_observation
    assert draft.basis["explaining_condition"] == "resolution"
    assert draft.basis["how"] == "differs"
    assert any(c.key == "resolution" and c.value_text == "64x64"
               for c in draft.experiment.planned_conditions)  # fmt: skip


def test_no_conflict_draft_when_nothing_stated_could_explain_the_pair() -> None:
    a = side(WORLDSIM, "BAIR", "88.2")
    b = side(WORLDSIM, "BAIR", "131.5")
    bare = analyse(replace(a, conditions=()), replace(b, conditions=()))
    with pytest.raises(InvalidInputError):
        draft_from_conflict(a, b, bare, assessment_id=uuid4())


def test_a_condition_both_sides_give_the_same_value_explains_nothing() -> None:
    # Both datasets only inferred, and equal: no reason the pair could disagree.
    inferred = SideCondition("dataset", "BAIR", None, ConditionValueSource.INFERRED)
    a = replace(side(WORLDSIM, "BAIR", "88.2"), conditions=(inferred,))
    b = replace(side(WORLDSIM, "BAIR", "131.5"), conditions=(inferred,))
    with pytest.raises(InvalidInputError):
        draft_from_conflict(a, b, analyse(a, b), assessment_id=uuid4())


def test_a_condition_only_one_side_states_can_explain_the_pair() -> None:
    horizon = SideCondition("resolution", "64x64", None, ConditionValueSource.STATED, uuid4())
    a = side(WORLDSIM, "BAIR", "88.2", title="Paper A", extra=(horizon,))
    b = side(WORLDSIM, "BAIR", "131.5", title="Paper B")

    draft = draft_from_conflict(a, b, analyse(a, b), assessment_id=uuid4())

    assert draft.basis["explaining_condition"] == "resolution"
    assert draft.basis["how"] == "one_sided"
    assert "Paper B does not state it" in draft.statement
