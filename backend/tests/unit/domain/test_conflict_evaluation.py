"""Scoring conflict detection and assessment against gold pairs (Metric Definitions §8)."""

import hashlib
import json
from decimal import Decimal
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import jsonschema
import pytest
from pydantic import ValidationError

from app.domain.analysis.conflicts import (
    ClaimSide,
    NamedEntity,
    ResultSide,
    SideCondition,
)
from app.domain.common.errors import InvalidInputError
from app.domain.evaluation.conflict_metrics import (
    Names,
    align_side,
    condition_f1,
    report,
    score_pairs,
)
from app.domain.evaluation.conflict_pairs import GoldConflictPair, GoldSide
from app.domain.extraction.verification import name_key
from app.domain.vocabulary import (
    ClaimType,
    ConditionValueSource,
    ConflictType,
    EntityType,
    EpistemicStatus,
    MetricDirection,
    ReviewStatus,
    ValueOrigin,
)
from app.infrastructure.evaluation.questions import load_pairs
from tests.support.pdf import intelligence_papers, second_paper

FIXTURE = Path(__file__).resolve().parents[2] / "data" / "conflict_benchmark"
SCHEMA = Path(__file__).resolve().parents[4] / "evaluations/contradiction_pairs/pair.schema.json"

ACCURACY, RESNET, VGG = uuid4(), uuid4(), uuid4()
V1, V2, V3 = uuid4(), uuid4(), uuid4()
HASHES = {"P1": "1" * 64, "P2": "2" * 64, "P3": "3" * 64}
VERSIONS = {HASHES["P1"]: V1, HASHES["P2"]: V2, HASHES["P3"]: V3}
NAMES = Names(
    {
        ACCURACY: frozenset({name_key("accuracy"), name_key("top-1 accuracy")}),
        RESNET: frozenset({name_key("ResNet"), name_key("ResNet-50")}),
        VGG: frozenset({name_key("VGG")}),
    }
)
KEYS = {"task": "classification", "dataset": "ImageNet", "split": "val"}


def stated(values: dict[str, str]) -> tuple[SideCondition, ...]:
    return tuple(
        SideCondition(key, value, None, ConditionValueSource.STATED, uuid4())
        for key, value in values.items()
    )


def result(version: UUID, value: str, *, subject: UUID = RESNET) -> ResultSide:
    return ResultSide(
        result_id=uuid4(),
        paper_id=version,  # one paper per version keeps the papers apart
        paper_title="A paper",
        paper_version_id=version,
        version_label="v1",
        metric_id=ACCURACY,
        metric_name="accuracy",
        subject_id=subject,
        subject_name="ResNet" if subject == RESNET else "VGG",
        value_text=value,
        value_numeric=Decimal(value),
        unit=None,
        direction=MetricDirection.HIGHER_IS_BETTER,
        value_origin=ValueOrigin.OWN_MEASUREMENT,
        review_status=ReviewStatus.HUMAN_VERIFIED,
        conditions_accepted=True,
        conditions=stated(KEYS),
        evidence_span_ids=(uuid4(),),
    )


def claim(version: UUID, text: str) -> ClaimSide:
    return ClaimSide(
        claim_id=uuid4(),
        paper_id=version,
        paper_title="A paper",
        paper_version_id=version,
        version_label="v1",
        claim_type=ClaimType.EMPIRICAL_FINDING,
        proposition=text,
        epistemic_status=EpistemicStatus.AUTHOR_INTERPRETED,
        qualifiers=(),
        review_status=ReviewStatus.PROPOSED,
        entities=(NamedEntity(RESNET, "ResNet", EntityType.METHOD),),
        conditions=(),
        evidence_span_ids=(uuid4(),),
    )


def ref(paper: str) -> dict[str, str]:
    digest = HASHES.get(paper, "f" * 64)
    return {"corpus_paper_id": paper, "version_label": "v1", "content_hash": f"sha256:{digest}"}


def gold_result(paper: str, value: str, **extra: str) -> dict[str, Any]:
    return {
        "side_type": "result",
        "paper_version": ref(paper),
        "page": 1,
        "exact_text": f"ResNet {value}",
        "metric": extra.pop("metric", "Top-1 Accuracy"),
        "value": value,
        **extra,
    }


def gold_claim(paper: str, text: str) -> dict[str, Any]:
    return {"side_type": "claim", "paper_version": ref(paper), "page": 1, "exact_text": text}


def gold(
    number: int, a: dict[str, Any], b: dict[str, Any], kind: str, **extra: Any
) -> GoldConflictPair:
    return GoldConflictPair.model_validate(
        {
            "pair_id": f"CP-{number:04d}",
            "benchmark_version": "0.1.0",
            "split": "dev",
            "side_a": a,
            "side_b": b,
            "conflict_type": kind,
            "matching_conditions": [],
            "differing_conditions": [],
            "unknown_conditions": [],
            "alternative_explanations": [],
            "provenance": {"annotator": "test", "guideline_version": "1.0.0"},
            **extra,
        }
    )


# ------------------------------------------------------------------------------ gold data
def test_the_fixture_pairs_load_and_match_the_schema_and_the_generated_papers() -> None:
    pairs = load_pairs(FIXTURE)

    assert [pair.pair_id for pair in pairs] == [f"CP-{n}" for n in range(9001, 9007)]
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text("utf-8")))
    for path in sorted(FIXTURE.glob("*.json")):
        validator.validate(json.loads(path.read_text("utf-8")))
    papers = {**intelligence_papers(), "dreamflow": second_paper()}
    expected = {
        f"FIX-{name.upper()}": hashlib.sha256(data).hexdigest() for name, data in papers.items()
    }
    for pair in pairs:
        for side in (pair.side_a, pair.side_b):
            assert side.paper_version.sha256 == expected[side.paper_version.corpus_paper_id]
    assert [pair.kind for pair in pairs].count("claim-claim") == 1
    assert sum(1 for pair in pairs if pair.is_conflict) == 4


@pytest.mark.parametrize(
    "change",
    [
        {"side_a": gold_claim("P1", "ResNet wins.") | {"metric": "accuracy"}},
        {"side_a": {**gold_result("P1", "70.0"), "value": "about 70"}},
        {"side_a": {key: v for key, v in gold_result("P1", "70.0").items() if key != "metric"}},
        {"differing_conditions": [{"key": "split", "a": "val"}]},
        {"conflict_type": "contradiction"},
        {"provenance": {"annotator": "test"}},
        {"reviewer": "someone"},
    ],
)
def test_a_pair_file_that_breaks_the_schema_is_refused(change: dict[str, Any]) -> None:
    item = json.loads((FIXTURE / "CP-9001.json").read_text("utf-8"))
    item["side_a"] = gold_result("P1", "70.0")
    item.update(change)
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text("utf-8")))

    with pytest.raises(ValidationError):
        GoldConflictPair.model_validate(item)
    assert not validator.is_valid(item)


@pytest.mark.parametrize(
    "change",
    [
        {"matching_conditions": [{"key": "split"}], "unknown_conditions": [{"key": "split"}]},
        {"side_b": gold_result("P1", "70.0")},
    ],
)
def test_rules_the_schema_cannot_express_are_enforced_on_load(change: dict[str, Any]) -> None:
    item = json.loads((FIXTURE / "CP-9001.json").read_text("utf-8"))
    item["side_a"] = gold_result("P1", "70.0")
    item.update(change)

    with pytest.raises(ValidationError):
        GoldConflictPair.model_validate(item)


def test_an_empty_folder_of_pairs_is_refused(tmp_path: Path) -> None:
    (tmp_path / "pair.schema.json").write_text("{}", encoding="utf-8")
    with pytest.raises(InvalidInputError, match="no contradiction pair files"):
        load_pairs(tmp_path)


# ------------------------------------------------------------------------------ alignment
def test_a_result_side_is_found_by_metric_alias_and_value() -> None:
    row = result(V1, "70.0")
    side = GoldSide.model_validate(gold_result("P1", "70"))

    assert align_side(side, V1, [row, result(V2, "70.0")], [], NAMES).side == row
    assert align_side(side, V1, [result(V1, "71.0")], [], NAMES).reason == (
        "no current result of the paper version has this metric and value"
    )
    assert align_side(side, None, [row], [], NAMES).reason == "paper version not in this project"


def test_a_result_side_that_names_two_results_asks_for_the_method() -> None:
    resnet, vgg = result(V1, "70.0"), result(V1, "70.0", subject=VGG)
    vague = GoldSide.model_validate(gold_result("P1", "70.0"))
    named = GoldSide.model_validate(gold_result("P1", "70.0", subject="ResNet-50"))

    assert align_side(vague, V1, [resnet, vgg], [], NAMES).reason == (
        "2 results match; name the method or the dataset in the gold side"
    )
    assert align_side(named, V1, [resnet, vgg], [], NAMES).side == resnet
    by_dataset = GoldSide.model_validate(gold_result("P1", "70.0", dataset="CIFAR-10"))
    assert align_side(by_dataset, V1, [resnet], [], NAMES).side is None


def test_a_claim_side_is_found_by_its_sentence() -> None:
    found = claim(V1, "ResNet improves accuracy on ImageNet.")
    side = GoldSide.model_validate(gold_claim("P1", "ResNet improves  accuracy on ImageNet"))

    assert align_side(side, V1, [], [found, claim(V2, found.proposition)], NAMES).side == found
    assert align_side(side, V1, [], [claim(V1, "VGG is slower.")], NAMES).reason == (
        "no current claim of the paper version states this text"
    )


# -------------------------------------------------------------------------------- scoring
@pytest.mark.parametrize(
    ("system", "gold_keys", "expected"),
    [
        (set(), set(), 1.0),
        ({"split"}, set(), 0.0),
        (set(), {"split"}, 0.0),
        ({"split", "seed"}, {"split"}, 2 / 3),
        ({"split"}, {"split"}, 1.0),
    ],
)
def test_condition_comparison_f1(system: set[str], gold_keys: set[str], expected: float) -> None:
    assert condition_f1(frozenset(system), frozenset(gold_keys)) == pytest.approx(expected)


def test_detection_and_assessment_are_scored_against_the_gold_pairs() -> None:
    r1, r2, r3 = result(V1, "70.0"), result(V2, "80.0"), result(V3, "80.4")
    yes = claim(V1, "ResNet improves accuracy.")
    no = claim(V2, "ResNet does not improve accuracy.")
    pairs = [
        gold(1, gold_result("P1", "70.0"), gold_result("P2", "80.0"), "direct_empirical"),
        gold(2, gold_result("P2", "80.0"), gold_result("P3", "80.4"), "no_conflict"),
        # A value nobody reports: the side is not found and the conflict counts as missed.
        gold(3, gold_result("P1", "70.0"), gold_result("P3", "99.0"), "direct_empirical"),
        gold(
            4,
            gold_claim("P1", "ResNet improves accuracy"),
            gold_claim("P2", "ResNet does not improve accuracy"),
            "conditional",
            differing_conditions=[{"key": "dataset", "a": "ImageNet", "b": "CIFAR-10"}],
        ),
    ]

    scoring = score_pairs(pairs, VERSIONS, [r1, r2, r3], [yes, no], NAMES)
    outputs = report(scoring, resamples=50)

    metrics = outputs["metrics"]
    # Flagged: r1-r2 and the claims (both gold conflicts) and r1-r3, which no gold pair names.
    assert outputs["detection"]["pairs_flagged"] == 3
    assert outputs["detection"]["flagged_outside_gold"] == 1
    assert (
        metrics["conflict_precision"]["numerator"],
        metrics["conflict_precision"]["denominator"],
    ) == (2, 3)
    assert metrics["conflict_precision_annotated"]["numerator"] == 2
    assert metrics["conflict_precision_annotated"]["denominator"] == 2
    assert (metrics["conflict_recall"]["numerator"], metrics["conflict_recall"]["denominator"]) == (
        2,
        3,
    )
    accuracy = metrics["conflict_type_accuracy"]
    assert (accuracy["numerator"], accuracy["denominator"]) == (2, 3)
    assert accuracy["estimate"]["mean"] == pytest.approx(0.6667, abs=1e-4)
    assert accuracy["estimate"]["ci95_low"] <= accuracy["estimate"]["mean"]
    conditions = metrics["condition_comparison_accuracy"]
    assert conditions["denominator"] == 3
    assert conditions["estimate"]["mean"] == pytest.approx(0.6667, abs=1e-4)
    assert outputs["confusion"] == {
        "conditional": {"insufficient_evidence": 1},
        "direct_empirical": {"direct_empirical": 1},
        "no_conflict": {"no_conflict": 1},
    }
    assert outputs["unaligned"] == [
        {
            "pair_id": "CP-0003",
            "side": "b",
            "reason": "no current result of the paper version has this metric and value",
        }
    ]
    by_id = {pair["pair_id"]: pair for pair in outputs["pairs"]}
    assert by_id["CP-0002"]["detected"] is False
    assert by_id["CP-0002"]["type_correct"] is True
    assert by_id["CP-0003"]["system_type"] is None
    assert outputs["slices"]["kind"]["claim-claim"]["conflict_recall"]["numerator"] == 1
    assert outputs["gating"] == ["conflict_precision"]


def test_a_pair_named_twice_or_against_itself_is_reported_not_scored_twice() -> None:
    r1, r2 = result(V1, "70.0"), result(V2, "80.0")
    a, b = gold_result("P1", "70.0"), gold_result("P2", "80.0")
    pairs = [
        gold(1, a, b, "direct_empirical"),
        gold(2, b, a, "direct_empirical"),
        gold(3, a, {**a, "exact_text": "ResNet 70.0 (again)"}, "no_conflict"),
    ]

    outputs = report(score_pairs(pairs, VERSIONS, [r1, r2], [], NAMES), resamples=0)

    assert [row["reason"] for row in outputs["unaligned"]] == [
        "the same pair as CP-0001",
        "both sides name the same item",
    ]
    assert outputs["metrics"]["conflict_type_accuracy"]["denominator"] == 1


def test_nothing_flagged_has_no_precision_estimate_but_reports_its_denominator() -> None:
    pairs = [gold(1, gold_result("P1", "70.0"), gold_result("P2", "80.4"), "no_conflict")]

    outputs = report(score_pairs(pairs, VERSIONS, [result(V1, "70.0")], [], NAMES))

    precision = outputs["metrics"]["conflict_precision"]
    assert precision == {"numerator": 0, "denominator": 0, "estimate": None}
    assert outputs["metrics"]["conflict_recall"]["denominator"] == 0
    assert outputs["pairs_aligned"] == 0
    assert ConflictType.NO_CONFLICT.value in {pair["gold_type"] for pair in outputs["pairs"]}
