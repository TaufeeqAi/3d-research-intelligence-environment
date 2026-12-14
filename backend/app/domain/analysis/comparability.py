"""Whether two reported results can be compared (Domain Specification §6).

The level is computed by this code from the conditions recorded with each result. It is never
assigned by a model, and every level names the condition keys that decided it, so a reader can
see why two numbers do or do not belong side by side.

Conditions that nobody has accepted yet (their experiment is still ``proposed``) can only lower
the level: two stated values that differ make the results ``not_comparable`` whether or not
they were reviewed, but agreement counts only when both sides were accepted. Unreviewed
agreement leaves the key unconfirmed and the pair at most ``comparable_with_caveats``.

An inferred value never decides a level (§6.2: only stated values are known to differ). When
inferred values differ, the key is still unconfirmed, and it is also listed under
``inferred_differences``, so that a reader is not left to think the two sides agree.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.domain.extraction.verification import name_key
from app.domain.vocabulary import ComparabilityLevel, ConditionValueSource, ValueOrigin


class MetricFamily(StrEnum):
    PIXEL = "pixel"  # pixel, structural and perceptual: PSNR, SSIM, LPIPS, MSE
    DISTRIBUTIONAL = "distributional"  # FVD, KVD, FID
    CONTROL = "control"  # scores from interacting with an environment
    OTHER = "other"  # a metric the specification does not classify yet


class Flag(StrEnum):
    # One side copied its number from a cited paper instead of measuring it.
    COPIED_BASELINE = "copied_baseline"
    # At least one side's conditions belong to an experiment nobody has accepted yet.
    CONDITIONS_UNREVIEWED = "conditions_unreviewed"


_FAMILIES: dict[str, MetricFamily] = {
    name_key(name): family
    for family, names in (
        (MetricFamily.PIXEL, ("PSNR", "SSIM", "LPIPS", "MSE", "peak signal-to-noise ratio")),
        (MetricFamily.DISTRIBUTIONAL, ("FVD", "KVD", "FID", "Frechet Video Distance")),
        (MetricFamily.CONTROL, ("success rate", "return", "episode return", "score")),
    )
    for name in names
}

# Key conditions by metric family (§6.1). Two keys need more than a fixed list and are added
# by key_conditions(): samples_per_input under best-of-n sampling, and the LPIPS backbone.
_KEYS: dict[MetricFamily, tuple[str, ...]] = {
    MetricFamily.PIXEL: (
        "task",
        "dataset",
        "split",
        "resolution",
        "context_frames",
        "prediction_horizon",
        "action_conditioned",
        "sample_selection",
        "frame_aggregation",
    ),
    MetricFamily.DISTRIBUTIONAL: (
        "task",
        "dataset",
        "split",
        "resolution",
        "context_frames",
        "context_frames_in_metric",
        "action_conditioned",
        "fvd_sample_count",
        "fvd_feature_extractor",
        "fvd_reference_set",
        "metric_implementation",
    ),
    MetricFamily.CONTROL: (
        "environment_suite",
        "interaction_budget",
        "action_repeat",
        "sticky_actions",
        "score_aggregation",
        "seeds",
        "evaluation_episodes",
    ),
    # Not in the specification: the smallest set without which no two numbers are
    # comparable. A metric is classified by adding it to _FAMILIES above.
    MetricFamily.OTHER: ("task", "dataset", "split"),
}

# For distributional metrics the clip is fixed by either key (§6.1: "prediction_horizon or
# evaluated_clip_length"); the first one stated on both sides decides.
HORIZON_KEYS = ("prediction_horizon", "evaluated_clip_length")

# A planned condition is stated by the plan it belongs to (an experiment proposal).
STATED_SOURCES = frozenset(
    {
        ConditionValueSource.STATED,
        ConditionValueSource.STATED_ELSEWHERE,
        ConditionValueSource.PLANNED,
    }
)
_TIMES = "\N{MULTIPLICATION SIGN}"
_BOOLEANS = {"true": "true", "yes": "true", "false": "false", "no": "false"}


def metric_family(metric_name: str | None) -> MetricFamily:
    return _FAMILIES.get(name_key(metric_name or ""), MetricFamily.OTHER)


def normalize_value(value_text: str | None, unit: str | None) -> str:
    """The comparison form of a condition value: "64 x 64" (with a multiplication sign or a
    letter) equals "64x64", "10 fps" equals "10fps", and "yes" equals "true"."""
    key = name_key(f"{(value_text or '').replace(_TIMES, 'x')} {unit or ''}")
    return _BOOLEANS.get(key, key)


@dataclass(frozen=True, slots=True)
class StatedCondition:
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource

    @property
    def has_value(self) -> bool:
        return self.value_source is not ConditionValueSource.NOT_REPORTED and bool(
            (self.value_text or "").strip()
        )

    @property
    def stated(self) -> bool:
        return self.value_source in STATED_SOURCES and self.has_value

    @property
    def normalized(self) -> str:
        return normalize_value(self.value_text, self.unit)


@dataclass(frozen=True, slots=True)
class ReportedResult:
    metric_id: UUID
    metric_name: str | None
    value_origin: ValueOrigin
    conditions: Mapping[str, StatedCondition]
    # Whether the conditions belong to an accepted experiment (machine- or human-verified).
    conditions_accepted: bool


@dataclass(frozen=True, slots=True)
class Comparability:
    level: ComparabilityLevel
    family: MetricFamily
    same_metric: bool
    # Key conditions stated on both sides with different values.
    differing: tuple[str, ...]
    # Key conditions that are not stated, only inferred, or unreviewed on at least one side.
    unconfirmed: tuple[str, ...]
    # Other conditions stated on both sides with different values (training data, model size).
    non_key_differences: tuple[str, ...]
    flags: tuple[Flag, ...]
    # Key conditions whose values differ where at least one side is only inferred.
    inferred_differences: tuple[str, ...] = ()

    def as_json(self) -> dict[str, object]:
        return {
            "level": self.level.value,
            "metric_family": self.family.value,
            "same_metric": self.same_metric,
            "differing": list(self.differing),
            "unconfirmed": list(self.unconfirmed),
            "non_key_differences": list(self.non_key_differences),
            "inferred_differences": list(self.inferred_differences),
            "flags": [flag.value for flag in self.flags],
        }


def key_conditions(
    family: MetricFamily, metric_name: str | None, *sides: Mapping[str, StatedCondition]
) -> tuple[str, ...]:
    keys = list(_KEYS[family])
    if family is MetricFamily.PIXEL:
        if name_key(metric_name or "") == "lpips":
            keys.append("lpips_backbone")
        best_of_n = any(
            side.get("sample_selection") is not None
            and side["sample_selection"].normalized == "bestofn"
            for side in sides
        )
        if best_of_n:
            keys.append("samples_per_input")
    return tuple(keys)


def _flags(a: ReportedResult, b: ReportedResult) -> tuple[Flag, ...]:
    flags: list[Flag] = []
    if ValueOrigin.COPIED_FROM_CITED_WORK in (a.value_origin, b.value_origin):
        flags.append(Flag.COPIED_BASELINE)
    if not (a.conditions_accepted and b.conditions_accepted):
        flags.append(Flag.CONDITIONS_UNREVIEWED)
    return tuple(flags)


def compare(a: ReportedResult, b: ReportedResult) -> Comparability:
    """The comparability level of two results, with the keys that decided it."""
    family = metric_family(a.metric_name)
    flags = _flags(a, b)
    if a.metric_id != b.metric_id:
        return Comparability(ComparabilityLevel.NOT_COMPARABLE, family, False, (), (), (), flags)
    accepted = a.conditions_accepted and b.conditions_accepted
    differing: list[str] = []
    unconfirmed: list[str] = []
    inferred: list[str] = []

    def check(key: str) -> bool | None:
        """True when the key agrees and counts, False when it differs, None when unsettled."""
        left, right = a.conditions.get(key), b.conditions.get(key)
        if left is None or right is None:
            return None
        if not (left.stated and right.stated):
            if left.has_value and right.has_value and left.normalized != right.normalized:
                inferred.append(key)
            return None
        if left.normalized != right.normalized:
            return False
        return True if accepted else None

    keys = key_conditions(family, a.metric_name, a.conditions, b.conditions)
    for key in keys:
        outcome = check(key)
        if outcome is False:
            differing.append(key)
        elif outcome is None:
            unconfirmed.append(key)
    covered = set(keys)
    if family is MetricFamily.DISTRIBUTIONAL:
        covered.update(HORIZON_KEYS)
        outcomes = [check(key) for key in HORIZON_KEYS]
        decided = next((o for o in outcomes if o is not None), None)
        if decided is False:
            differing.append(
                next(k for k, o in zip(HORIZON_KEYS, outcomes, strict=True) if o is False)
            )
        elif decided is None:
            unconfirmed.append(HORIZON_KEYS[0])

    non_key = sorted(
        key
        for key in _shared_keys(a.conditions, b.conditions)
        if key not in covered and _differs(a.conditions[key], b.conditions[key])
    )
    if differing:
        level = ComparabilityLevel.NOT_COMPARABLE
    elif unconfirmed or non_key:
        level = ComparabilityLevel.COMPARABLE_WITH_CAVEATS
    else:
        level = ComparabilityLevel.COMPARABLE
    return Comparability(
        level,
        family,
        True,
        tuple(differing),
        tuple(unconfirmed),
        tuple(non_key),
        flags,
        tuple(inferred),
    )


def _shared_keys(*sides: Mapping[str, StatedCondition]) -> Iterable[str]:
    first, *rest = sides
    return (key for key in first if all(key in side for side in rest))


def _differs(left: StatedCondition, right: StatedCondition) -> bool:
    return left.stated and right.stated and left.normalized != right.normalized
