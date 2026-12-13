"""Comparability of two reported results (Domain Specification §6)."""

from collections.abc import Mapping
from uuid import UUID, uuid4

import pytest

from app.domain.analysis.comparability import (
    Flag,
    MetricFamily,
    ReportedResult,
    StatedCondition,
    compare,
    key_conditions,
    metric_family,
    normalize_value,
)
from app.domain.vocabulary import ComparabilityLevel, ConditionValueSource, ValueOrigin

FVD = uuid4()
PSNR = uuid4()
STATED = ConditionValueSource.STATED
INFERRED = ConditionValueSource.INFERRED
NOT_REPORTED = ConditionValueSource.NOT_REPORTED

# Every key condition of a distributional metric, stated.
FVD_PROTOCOL: dict[str, str | tuple[str | None, ConditionValueSource]] = {
    "task": "action-conditioned video prediction",
    "dataset": "BAIR Robot Pushing",
    "split": "test",
    "resolution": "64x64",
    "context_frames": "2",
    "prediction_horizon": "28",
    "context_frames_in_metric": "false",
    "action_conditioned": "true",
    "fvd_sample_count": "256",
    "fvd_feature_extractor": "I3D (Kinetics-400)",
    "fvd_reference_set": "test split, 256 videos",
    "metric_implementation": "authors' code",
}


def result(
    conditions: Mapping[str, str | tuple[str | None, ConditionValueSource]],
    *,
    metric: UUID = FVD,
    name: str = "FVD",
    accepted: bool = True,
    origin: ValueOrigin = ValueOrigin.OWN_MEASUREMENT,
) -> ReportedResult:
    stated = {
        key: StatedCondition(value, None, STATED)
        if isinstance(value, str)
        else StatedCondition(value[0], None, value[1])
        for key, value in conditions.items()
    }
    return ReportedResult(metric, name, origin, stated, accepted)


def test_metrics_are_classified_into_the_families_of_the_specification() -> None:
    assert metric_family("FVD") is MetricFamily.DISTRIBUTIONAL
    assert metric_family("fid") is MetricFamily.DISTRIBUTIONAL
    assert metric_family("PSNR") is MetricFamily.PIXEL
    assert metric_family("LPIPS") is MetricFamily.PIXEL
    assert metric_family("success rate") is MetricFamily.CONTROL
    assert metric_family("CLIPSIM") is MetricFamily.OTHER
    assert metric_family(None) is MetricFamily.OTHER


@pytest.mark.parametrize(
    ("left", "right"),
    [("64 \N{MULTIPLICATION SIGN} 64", "64x64"), ("Yes", "true"), ("10 fps", "10fps")],
)
def test_values_are_compared_in_a_normalized_form(left: str, right: str) -> None:
    assert normalize_value(left, None) == normalize_value(right, None)


def test_a_value_and_its_unit_are_compared_together() -> None:
    assert normalize_value("10", "fps") == normalize_value("10 fps", None)
    assert normalize_value("10", "fps") != normalize_value("10", "frames")


def test_the_same_protocol_stated_and_accepted_on_both_sides_is_comparable() -> None:
    found = compare(result(FVD_PROTOCOL), result(FVD_PROTOCOL))

    assert found.level is ComparabilityLevel.COMPARABLE
    assert (found.differing, found.unconfirmed, found.flags) == ((), (), ())


def test_different_metrics_are_never_comparable() -> None:
    found = compare(result(FVD_PROTOCOL), result(FVD_PROTOCOL, metric=PSNR, name="PSNR"))

    assert found.level is ComparabilityLevel.NOT_COMPARABLE
    assert found.same_metric is False


def test_a_key_condition_stated_differently_makes_results_not_comparable() -> None:
    found = compare(result(FVD_PROTOCOL), result({**FVD_PROTOCOL, "resolution": "128x128"}))

    assert found.level is ComparabilityLevel.NOT_COMPARABLE
    assert found.differing == ("resolution",)


def test_a_stated_difference_counts_even_before_review() -> None:
    found = compare(
        result(FVD_PROTOCOL), result({**FVD_PROTOCOL, "context_frames": "5"}, accepted=False)
    )

    assert found.level is ComparabilityLevel.NOT_COMPARABLE
    assert found.differing == ("context_frames",)
    assert Flag.CONDITIONS_UNREVIEWED in found.flags


def test_agreement_counts_only_once_both_sides_were_accepted() -> None:
    found = compare(result(FVD_PROTOCOL), result(FVD_PROTOCOL, accepted=False))

    assert found.level is ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    assert set(found.unconfirmed) == set(FVD_PROTOCOL)
    assert found.flags == (Flag.CONDITIONS_UNREVIEWED,)


def test_a_key_condition_not_reported_on_one_side_leaves_a_caveat() -> None:
    found = compare(
        result(FVD_PROTOCOL), result({**FVD_PROTOCOL, "fvd_sample_count": (None, NOT_REPORTED)})
    )

    assert found.level is ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    assert found.unconfirmed == ("fvd_sample_count",)
    assert found.inferred_differences == ()


def test_a_missing_key_condition_leaves_a_caveat() -> None:
    reduced = {k: v for k, v in FVD_PROTOCOL.items() if k != "split"}

    found = compare(result(FVD_PROTOCOL), result(reduced))

    assert found.level is ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    assert found.unconfirmed == ("split",)


def test_inferred_values_never_decide_but_their_difference_is_reported() -> None:
    found = compare(
        result({**FVD_PROTOCOL, "dataset": ("Kinetics-600", INFERRED)}),
        result({**FVD_PROTOCOL, "dataset": ("BAIR Robot Pushing", INFERRED)}),
    )

    assert found.level is ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    assert found.differing == ()
    assert found.unconfirmed == ("dataset",)
    assert found.inferred_differences == ("dataset",)


def test_inferred_values_that_agree_are_not_reported_as_differences() -> None:
    inferred = {**FVD_PROTOCOL, "dataset": ("BAIR Robot Pushing", INFERRED)}

    found = compare(result(inferred), result(inferred))

    assert found.unconfirmed == ("dataset",)
    assert found.inferred_differences == ()


def test_a_different_non_key_condition_leaves_a_caveat() -> None:
    found = compare(
        result({**FVD_PROTOCOL, "training_data": "BAIR"}),
        result({**FVD_PROTOCOL, "training_data": "BAIR + RoboNet"}),
    )

    assert found.level is ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    assert found.differing == ()
    assert found.non_key_differences == ("training_data",)


def test_the_clip_of_a_distributional_metric_may_be_fixed_by_its_evaluated_length() -> None:
    by_length = {k: v for k, v in FVD_PROTOCOL.items() if k != "prediction_horizon"}

    same = compare(
        result({**by_length, "evaluated_clip_length": "16"}),
        result({**by_length, "evaluated_clip_length": "16"}),
    )
    different = compare(
        result({**by_length, "evaluated_clip_length": "16"}),
        result({**by_length, "evaluated_clip_length": "30"}),
    )
    neither = compare(result(by_length), result(by_length))

    assert same.level is ComparabilityLevel.COMPARABLE
    assert different.differing == ("evaluated_clip_length",)
    assert neither.unconfirmed == ("prediction_horizon",)


def test_lpips_adds_its_backbone_and_best_of_n_sampling_adds_the_sample_count() -> None:
    plain = {"sample_selection": StatedCondition("single sample", None, STATED)}
    best = {"sample_selection": StatedCondition("best_of_n", None, STATED)}

    assert "lpips_backbone" in key_conditions(MetricFamily.PIXEL, "LPIPS", plain, plain)
    assert "lpips_backbone" not in key_conditions(MetricFamily.PIXEL, "PSNR", plain, plain)
    assert "samples_per_input" in key_conditions(MetricFamily.PIXEL, "PSNR", plain, best)
    assert "samples_per_input" not in key_conditions(MetricFamily.PIXEL, "PSNR", plain, plain)


def test_an_unclassified_metric_is_compared_on_task_dataset_and_split() -> None:
    protocol = {"task": "video generation", "dataset": "UCF-101", "split": "test"}

    found = compare(
        result(protocol, name="CLIPSIM"),
        result({**protocol, "resolution": "64x64"}, name="CLIPSIM"),
    )

    assert found.family is MetricFamily.OTHER
    assert found.level is ComparabilityLevel.COMPARABLE


def test_a_copied_baseline_is_flagged() -> None:
    found = compare(
        result(FVD_PROTOCOL), result(FVD_PROTOCOL, origin=ValueOrigin.COPIED_FROM_CITED_WORK)
    )

    assert found.level is ComparabilityLevel.COMPARABLE
    assert found.flags == (Flag.COPIED_BASELINE,)
