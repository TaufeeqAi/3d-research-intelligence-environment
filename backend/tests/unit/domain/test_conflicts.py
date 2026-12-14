"""Conflict candidates and their analysis (workflow D, ``conflict-rules-1``).

False conflicts are the critical risk (Metric Definitions §8): every rule leans towards
"insufficient evidence" when the papers do not state enough to tell.
"""

from decimal import Decimal
from uuid import UUID, uuid4

import pytest

from app.domain.analysis.conflicts import (
    ClaimSide,
    NamedEntity,
    ResultSide,
    SideCondition,
    Stance,
    analyse,
    claim_candidates,
    condition_evidence,
    detect,
    result_candidates,
    stance,
)
from app.domain.analysis.models import SideRef, pair_key
from app.domain.vocabulary import (
    ClaimType,
    ConditionValueSource,
    ConflictSideType,
    ConflictType,
    EntityType,
    EpistemicStatus,
    MetricDirection,
    ReviewStatus,
    ValueOrigin,
)

ACCURACY = uuid4()
LOSS = uuid4()
METHOD = uuid4()
OTHER_METHOD = uuid4()
STATED = ConditionValueSource.STATED
INFERRED = ConditionValueSource.INFERRED


def condition(key: str, value: str | None, source: ConditionValueSource = STATED) -> SideCondition:
    if value is None:
        return SideCondition(key, None, None, ConditionValueSource.NOT_REPORTED)
    return SideCondition(key, value, None, source, uuid4() if source is STATED else None)


def stated(**values: str) -> tuple[SideCondition, ...]:
    return tuple(condition(key, value) for key, value in values.items())


ALL_KEYS = stated(task="classification", dataset="ImageNet", split="val")


def result(
    value: str,
    *,
    paper: UUID | None = None,
    metric: UUID = ACCURACY,
    metric_name: str = "accuracy",
    subject: UUID | None = METHOD,
    conditions: tuple[SideCondition, ...] = ALL_KEYS,
    accepted: bool = True,
    origin: ValueOrigin = ValueOrigin.OWN_MEASUREMENT,
) -> ResultSide:
    number = value.split("±")[0].strip()
    return ResultSide(
        result_id=uuid4(),
        paper_id=paper or uuid4(),
        paper_title="A paper",
        paper_version_id=uuid4(),
        version_label="v1",
        metric_id=metric,
        metric_name=metric_name,
        subject_id=subject,
        subject_name="ResNet" if subject else None,
        value_text=value,
        value_numeric=Decimal(number),
        unit=None,
        direction=MetricDirection.HIGHER_IS_BETTER,
        value_origin=origin,
        review_status=ReviewStatus.HUMAN_VERIFIED if accepted else ReviewStatus.PROPOSED,
        conditions_accepted=accepted,
        conditions=conditions,
        evidence_span_ids=(uuid4(),),
    )


def claim(
    text: str,
    *,
    paper: UUID | None = None,
    entities: tuple[UUID, ...] = (METHOD,),
    conditions: tuple[SideCondition, ...] = (),
    qualifiers: tuple[str, ...] = (),
    claim_type: ClaimType = ClaimType.EMPIRICAL_FINDING,
) -> ClaimSide:
    return ClaimSide(
        claim_id=uuid4(),
        paper_id=paper or uuid4(),
        paper_title="A paper",
        paper_version_id=uuid4(),
        version_label="v1",
        claim_type=claim_type,
        proposition=text,
        epistemic_status=EpistemicStatus.MEASURED,
        qualifiers=qualifiers,
        review_status=ReviewStatus.PROPOSED,
        entities=tuple(NamedEntity(e, "ResNet", EntityType.METHOD) for e in entities),
        conditions=conditions,
        evidence_span_ids=(uuid4(),),
    )


# ------------------------------------------------------------------------------- stance
@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("Pretraining improves accuracy on ImageNet.", Stance.POSITIVE),
        ("ResNet outperforms the baseline.", Stance.POSITIVE),
        ("Pretraining does not improve accuracy on ImageNet.", Stance.NEGATIVE),
        ("Pretraining fails to help on small datasets.", Stance.NEGATIVE),
        ("We found no significant improvement from pretraining.", Stance.NEGATIVE),
        ("ResNet is evaluated on ImageNet.", Stance.NEUTRAL),
    ],
)
def test_a_claim_points_one_way_and_negations_are_read_first(text: str, expected: Stance) -> None:
    assert stance(text) is expected


def test_a_negative_result_claim_is_negative_whatever_its_wording() -> None:
    assert stance("ResNet improves accuracy.", ClaimType.NEGATIVE_RESULT) is Stance.NEGATIVE


def test_a_pair_has_one_key_whichever_side_is_named_first() -> None:
    a = SideRef(ConflictSideType.RESULT, uuid4())
    b = SideRef(ConflictSideType.CLAIM, uuid4())
    assert pair_key(a, b) == pair_key(b, a)
    assert pair_key(a, b) == "|".join(sorted((a.key, b.key)))


# ---------------------------------------------------------------------------- detection
def test_two_papers_reporting_different_numbers_for_the_same_thing_are_a_candidate() -> None:
    a, b = result("76.1"), result("79.4")
    assert result_candidates([a, b]) == [tuple(sorted((a, b), key=lambda r: str(r.result_id)))]


def test_numbers_that_agree_one_paper_or_different_datasets_are_not_candidates() -> None:
    paper = uuid4()
    within = [result("76.1"), result("76.5")]  # 0.5% apart
    same_paper = [result("76.1", paper=paper), result("79.4", paper=paper)]
    datasets = [
        result("76.1", conditions=stated(dataset="ImageNet")),
        result("79.4", conditions=stated(dataset="CIFAR-10")),
    ]
    no_method = [result("76.1", subject=None), result("79.4", subject=None)]
    other_metric = [result("76.1"), result("79.4", metric=LOSS)]

    for rows in (within, same_paper, datasets, no_method, other_metric):
        assert result_candidates(rows) == []


def test_an_inferred_dataset_that_differs_also_keeps_a_pair_apart() -> None:
    rows = [
        result("76.1", conditions=(condition("dataset", "ImageNet", INFERRED),)),
        result("79.4", conditions=(condition("dataset", "Places365", INFERRED),)),
    ]
    assert result_candidates(rows) == []


def test_claims_that_point_opposite_ways_about_the_same_method_are_a_candidate() -> None:
    yes = claim("ResNet improves accuracy on ImageNet.")
    no = claim("ResNet does not improve accuracy on ImageNet.")
    assert len(claim_candidates([yes, no])) == 1


def test_claims_from_one_paper_about_other_methods_or_without_direction_are_not() -> None:
    paper = uuid4()
    same_source = [
        claim("ResNet improves accuracy.", paper=paper),
        claim("ResNet does not improve accuracy.", paper=paper),
    ]
    other_method = [
        claim("ResNet improves accuracy."),
        claim("ViT does not improve accuracy.", entities=(OTHER_METHOD,)),
    ]
    neutral = [claim("ResNet improves accuracy."), claim("ResNet is evaluated on ImageNet.")]
    same_way = [claim("ResNet improves accuracy."), claim("ResNet outperforms VGG.")]
    for claims in (same_source, other_method, neutral, same_way):
        assert claim_candidates(claims) == []


def test_detection_lists_results_first_counts_what_it_read_and_says_when_it_stopped() -> None:
    results = [result("70"), result("75"), result("80")]  # three pairs
    claims = [claim("ResNet improves accuracy."), claim("ResNet does not improve accuracy.")]

    found = detect(results, claims, limit=2)

    assert len(found.pairs) == 2
    assert all(isinstance(side, ResultSide) for pair in found.pairs for side in pair)
    assert found.truncated
    assert found.counts == {
        "results_considered": 3,
        "claims_considered": 2,
        "result_pairs": 3,
        "claim_pairs": 1,
    }


# ----------------------------------------------------------------------------- analysis
def test_results_on_different_metrics_or_datasets_are_a_different_scope() -> None:
    metric = analyse(result("70"), result("80", metric=LOSS, metric_name="loss"))
    datasets = analyse(
        result("70", conditions=stated(task="classification", dataset="ImageNet", split="val")),
        result("80", conditions=stated(task="classification", dataset="CIFAR-10", split="val")),
    )
    assert metric.proposed_type is ConflictType.DIFFERENT_SCOPE
    assert datasets.proposed_type is ConflictType.DIFFERENT_SCOPE
    assert datasets.explanations[0]["kind"] == "different_setting"


def test_numbers_within_one_percent_are_no_conflict() -> None:
    assert analyse(result("80.0"), result("80.4")).proposed_type is ConflictType.NO_CONFLICT


def test_results_of_different_methods_are_a_comparison_not_a_conflict() -> None:
    analysis = analyse(result("70"), result("80", subject=OTHER_METHOD))

    assert analysis.proposed_type is ConflictType.NO_CONFLICT
    assert analysis.explanations[0]["kind"] == "different_subject"
    # Without a named method on one side the rules cannot tell, and say nothing of the kind.
    unnamed = analyse(result("70"), result("80", subject=None))
    assert unnamed.proposed_type is not ConflictType.NO_CONFLICT


def test_a_key_condition_stated_differently_makes_the_conflict_conditional() -> None:
    a = result("70", conditions=stated(task="classification", dataset="ImageNet", split="val"))
    b = result("80", conditions=stated(task="classification", dataset="ImageNet", split="test"))

    analysis = analyse(a, b)

    assert analysis.proposed_type is ConflictType.CONDITIONAL
    [row] = analysis.differing
    assert row["key"] == "split"
    assert row["key_condition"] is True
    assert {row["a"]["value"], row["b"]["value"]} == {"val", "test"}
    assert any(
        e["kind"] == "condition_differs" and e["key"] == "split" for e in analysis.explanations
    )
    assert {r["key"] for r in analysis.matching} == {"task", "dataset"}


def test_overlapping_reported_intervals_are_statistical_uncertainty() -> None:
    analysis = analyse(result("80 ± 5"), result("84 ± 3"))
    assert analysis.proposed_type is ConflictType.STATISTICAL_UNCERTAINTY
    assert analysis.explanations[0]["kind"] == "uncertainty_overlap"


def test_a_key_condition_that_is_only_inferred_leaves_the_evidence_insufficient() -> None:
    inferred = (
        condition("task", "classification"),
        condition("dataset", "ImageNet"),
        condition("split", "val", INFERRED),
    )
    analysis = analyse(result("70", conditions=inferred), result("80", conditions=ALL_KEYS))

    assert analysis.proposed_type is ConflictType.INSUFFICIENT_EVIDENCE
    [row] = analysis.unknown
    assert row["key"] == "split"
    assert row["inferred_difference"] is False
    assert any(e["kind"] == "condition_unknown" for e in analysis.explanations)


def test_a_non_key_difference_alone_is_methodological() -> None:
    a = result("70", conditions=(*ALL_KEYS, condition("model_size", "50M")))
    b = result("80", conditions=(*ALL_KEYS, condition("model_size", "300M")))
    analysis = analyse(a, b)
    assert analysis.proposed_type is ConflictType.METHODOLOGICAL
    assert analysis.differing[0]["key_condition"] is False


def test_only_reviewed_results_that_agree_on_every_key_are_a_direct_empirical_conflict() -> None:
    analysis = analyse(result("70"), result("80"))

    assert analysis.proposed_type is ConflictType.DIRECT_EMPIRICAL
    assert all(row["confirmed"] for row in analysis.matching)
    assert analysis.details["better_side"] in ("a", "b")
    assert analysis.details["relative_difference"] == "0.1250"
    assert analysis.details["rules"] == "conflict-rules-1"


def test_unreviewed_or_copied_values_are_named_as_explanations_to_rule_out() -> None:
    analysis = analyse(
        result("70", accepted=False),
        result("80", origin=ValueOrigin.COPIED_FROM_CITED_WORK),
    )
    kinds = {e["kind"] for e in analysis.explanations}
    assert {"unreviewed_value", "copied_value"} <= kinds


def test_opposite_claims_need_a_person_and_same_way_claims_do_not_conflict() -> None:
    yes = claim("ResNet improves accuracy.", qualifiers=("may",))
    no = claim("ResNet does not improve accuracy.")

    opposite = analyse(yes, no)
    agreeing = analyse(yes, claim("ResNet outperforms VGG."))
    scoped = analyse(
        claim("ResNet improves accuracy.", conditions=stated(dataset="ImageNet")),
        claim("ResNet does not improve accuracy.", conditions=stated(dataset="CIFAR-10")),
    )

    assert opposite.proposed_type is ConflictType.INSUFFICIENT_EVIDENCE
    assert {"claims_need_reading", "hedged_claim", "unreviewed_claim"} <= {
        e["kind"] for e in opposite.explanations
    }
    assert opposite.details["stances"] == {"a": "positive", "b": "negative"}
    assert agreeing.proposed_type is ConflictType.NO_CONFLICT
    assert scoped.proposed_type is ConflictType.DIFFERENT_SCOPE


def test_a_claim_against_a_result_is_left_to_a_person() -> None:
    analysis = analyse(claim("ResNet improves accuracy."), result("80"))
    assert analysis.proposed_type is ConflictType.INSUFFICIENT_EVIDENCE
    assert analysis.explanations[0]["kind"] == "claim_against_result"


def test_the_spans_of_the_compared_conditions_are_collected_per_side() -> None:
    a = result("70", conditions=stated(task="classification", dataset="ImageNet", split="val"))
    b = result("80", conditions=stated(task="classification", dataset="ImageNet", split="test"))
    analysis = analyse(a, b)
    rows = [*analysis.matching, *analysis.differing, *analysis.unknown]

    spans_a = condition_evidence(a, rows, "a")

    assert spans_a == {c.evidence_span_id for c in a.conditions}
    assert spans_a.isdisjoint(condition_evidence(b, rows, "b"))
