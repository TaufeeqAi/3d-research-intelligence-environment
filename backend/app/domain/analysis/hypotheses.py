"""Hypotheses: what makes one reviewable, its lifecycle, and template drafts (workflow E).

A hypothesis goes to review only when it can be tested: a null hypothesis (or the reason none
applies), a predicted observation, at least one falsification criterion, a record of what was
searched and a search for counter-evidence (invariant I8, requirement E1). The database refuses
an accepted hypothesis without them; this module says what is missing in words first.

The built-in drafter (``template-1``) writes a draft from a candidate gap or from a conflict
between two results, filling a fixed template from the reported results: a statement, a null
hypothesis, a prediction against a reported number, a falsification criterion and an
experiment proposal with comparable baselines. It invents no numbers and no names: everything
in a draft comes from the records it was drafted from. A draft is ``proposed`` and stays so
until a person accepts it (requirement E4).
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.domain.analysis.comparability import key_conditions, metric_family
from app.domain.analysis.conflicts import (
    RELATIVE_TOLERANCE,
    ConflictAnalysis,
    ResultSide,
    SideCondition,
)
from app.domain.analysis.gaps import CandidateGap
from app.domain.analysis.models import Hypothesis
from app.domain.common.errors import InvalidInputError
from app.domain.vocabulary import EvidenceRole, HypothesisStatus, MetricDirection

TEMPLATE_DRAFTER = "template-1"
MAX_BASELINES = 3
DEFAULT_SEEDS = (0, 1, 2)

REVIEW_REQUIREMENTS: Mapping[str, str] = {
    "null_hypothesis": "a null hypothesis, or the reason none applies",
    "predicted_observation": "a predicted observation",
    "falsification_criterion": "at least one falsification criterion",
    "coverage_record": "a record of what was searched",
    "counterevidence_search": "a search for counter-evidence",
}

# Ontology §5.4, as the database enforces it (migration 0007).
TRANSITIONS: frozenset[tuple[HypothesisStatus, HypothesisStatus]] = frozenset(
    {
        (HypothesisStatus.DRAFT, HypothesisStatus.PROPOSED),
        (HypothesisStatus.DRAFT, HypothesisStatus.ARCHIVED),
        (HypothesisStatus.PROPOSED, HypothesisStatus.UNDER_REVIEW),
        (HypothesisStatus.PROPOSED, HypothesisStatus.ARCHIVED),
        (HypothesisStatus.UNDER_REVIEW, HypothesisStatus.ACCEPTED),
        (HypothesisStatus.UNDER_REVIEW, HypothesisStatus.REJECTED),
        (HypothesisStatus.UNDER_REVIEW, HypothesisStatus.PROPOSED),
        (HypothesisStatus.ACCEPTED, HypothesisStatus.ARCHIVED),
        (HypothesisStatus.REJECTED, HypothesisStatus.ARCHIVED),
    }
)


def can_move(current: HypothesisStatus, target: HypothesisStatus) -> bool:
    return (current, target) in TRANSITIONS


def missing_for_review(hypothesis: Hypothesis, criteria: int) -> list[str]:
    """The requirements of review the hypothesis does not meet yet, by key."""
    missing: list[str] = []
    if not (hypothesis.null_hypothesis or hypothesis.null_not_applicable_reason):
        missing.append("null_hypothesis")
    if not hypothesis.predicted_observation:
        missing.append("predicted_observation")
    if criteria < 1:
        missing.append("falsification_criterion")
    if hypothesis.coverage_record_id is None:
        missing.append("coverage_record")
    if hypothesis.counterevidence_searched_at is None:
        missing.append("counterevidence_search")
    return missing


# ----------------------------------------------------------------------------------- drafts
@dataclass(frozen=True, slots=True)
class PlannedCondition:
    key: str
    value_text: str
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class ExperimentDraft:
    design_summary: str
    datasets: tuple[dict[str, Any], ...]
    metrics: tuple[dict[str, Any], ...]
    controls: tuple[str, ...]
    seeds: tuple[int, ...]
    planned_conditions: tuple[PlannedCondition, ...]
    # Reported results to compare against, best first.
    baseline_results: tuple[UUID, ...]


@dataclass(frozen=True, slots=True)
class EvidenceDraft:
    role: EvidenceRole
    result_id: UUID
    note: str


@dataclass(frozen=True, slots=True)
class HypothesisDraft:
    statement: str
    motivation: str
    null_hypothesis: str
    predicted_observation: str
    assumptions: tuple[str, ...]
    criteria: tuple[tuple[str, str], ...]  # (observable outcome, decision rule)
    experiment: ExperimentDraft
    evidence: tuple[EvidenceDraft, ...]
    basis: dict[str, Any] = field(default_factory=dict)


def _with_unit(value: str, unit: str | None) -> str:
    return f"{value} {unit}" if unit else value


def _describe(condition: SideCondition) -> str:
    return _with_unit(condition.value_text or "", condition.unit)


def _protocol_keys(metric_name: str) -> str:
    keys = key_conditions(metric_family(metric_name), metric_name)
    return ", ".join(key.replace("_", " ") for key in keys)


def _protocol(metric_name: str) -> str:
    return f"report {_protocol_keys(metric_name)}"


def _known(side: ResultSide) -> list[SideCondition]:
    return [c for c in side.conditions if c.has_value]


def _worse(direction: MetricDirection) -> str:
    return "lower" if direction is MetricDirection.HIGHER_IS_BETTER else "higher"


def _at_least(direction: MetricDirection) -> str:
    return "at least" if direction is MetricDirection.HIGHER_IS_BETTER else "at most"


def draft_from_gap(
    gap: CandidateGap,
    *,
    best: ResultSide | None,
    own: Sequence[ResultSide],
    baselines: Sequence[ResultSide],
    papers_searched: int,
) -> HypothesisDraft:
    """A transfer hypothesis: the method holds up on the dataset where it was not reported.

    The prediction is made against the best result reported on that dataset, so it can fail.
    """
    if (
        best is None
        or best.value_numeric is None
        or best.direction
        not in (
            MetricDirection.HIGHER_IS_BETTER,
            MetricDirection.LOWER_IS_BETTER,
        )
    ):
        raise InvalidInputError(
            f"no result on {gap.setting_label} has a number and a direction to predict against; "
            "write this hypothesis by hand"
        )
    s, d, m = gap.subject_name, gap.setting_label, gap.metric_name
    best_value = _with_unit(best.value_text, best.unit)
    best_subject = best.subject_name or "the best reported method"
    where = ", ".join(
        f"{_with_unit(r.value_text, r.unit)} on {_dataset(r) or 'an unnamed dataset'}"
        for r in own[:4]
    )
    conditions = _known(best)
    control = (
        f"Use the conditions of the {best_subject} result: "
        + "; ".join(f"{c.key.replace('_', ' ')} {_describe(c)}" for c in conditions)
        + "."
        if conditions
        else f"State every key condition of {m} ({_protocol_keys(m)}), which the "
        f"{best_subject} result does not."
    )
    supporting = [
        EvidenceDraft(
            EvidenceRole.SUPPORT,
            r.result_id,
            f"{s} reports {m} {_with_unit(r.value_text, r.unit)} on "
            f"{_dataset(r) or 'an unnamed dataset'}.",
        )
        for r in own[:4]
    ]
    context = [
        EvidenceDraft(
            EvidenceRole.CONTEXT,
            r.result_id,
            f"{r.subject_name or 'A method'} reports {m} "
            f"{_with_unit(r.value_text, r.unit)} on {d}.",
        )
        for r in baselines[:MAX_BASELINES]
    ]
    return HypothesisDraft(
        statement=(
            f"On {d}, {s} reaches a {m} at least as good as the best result reported there "
            f"({best_value}, {best_subject})."
        ),
        motivation=(
            f"{s} reports {m} elsewhere ({where}), but none of the {papers_searched} papers "
            f"searched reports a result of {s} on {d}, where {', '.join(gap.other_subjects)} "
            f"report {m}."
        ),
        null_hypothesis=f"On {d}, the {m} of {s} is {_worse(best.direction)} than {best_value}.",
        predicted_observation=(
            f"{s}, evaluated on {d} under the conditions of the {best_subject} result, reaches "
            f"a {m} of {_at_least(best.direction)} {best_value}."
        ),
        assumptions=(
            f"{d} under the conditions of the {best_subject} result is a fair test of {s}.",
            "The reported results this draft uses were read correctly from the papers.",
            f"No result of {s} on {d} exists outside the searched papers; the coverage record "
            "says what was searched.",
        ),
        criteria=(
            (
                f"{m} of {s} on {d}, measured under the conditions of the {best_subject} result",
                f"Rejected if, under conditions comparable with that result (Domain "
                f"Specification §6), the measured {m} is {_worse(best.direction)} than "
                f"{best_value}.",
            ),
        ),
        experiment=ExperimentDraft(
            design_summary=(
                f"Evaluate {s} on {d} with the conditions of the {best_subject} result and "
                f"compare with the results reported there."
            ),
            datasets=({"name": d, "version": None},),
            metrics=({"name": m, "protocol": _protocol(m)},),
            controls=(control, "Report every key condition, as the comparability rules need."),
            seeds=DEFAULT_SEEDS,
            planned_conditions=tuple(
                PlannedCondition(c.key, c.value_text or "", c.unit) for c in conditions
            ),
            baseline_results=tuple(r.result_id for r in baselines[:MAX_BASELINES]),
        ),
        evidence=(*supporting, *context),
        basis={"kind": "gap", "drafter": TEMPLATE_DRAFTER, "gap": gap.as_json()},
    )


def _dataset(side: ResultSide) -> str | None:
    condition = side.condition("dataset")
    return condition.value_text if condition is not None and condition.has_value else None


def _explaining_key(analysis: ConflictAnalysis) -> tuple[str, Mapping[str, Any], str] | None:
    """The condition that could explain a pair: stated differences first, then inferred
    differences, then a key one side states and the other does not."""
    for row in analysis.differing:
        if row.get("key_condition"):
            return row["key"], row, "differs"
    for row in analysis.unknown:
        if row.get("inferred_difference"):
            return row["key"], row, "inferred"
    for row in analysis.unknown:
        # Exactly one side states a value: the other may have measured under another one.
        if bool((row.get("a") or {}).get("value")) != bool((row.get("b") or {}).get("value")):
            return row["key"], row, "one_sided"
    return None


def draft_from_conflict(
    a: ResultSide, b: ResultSide, analysis: ConflictAnalysis, *, assessment_id: UUID
) -> HypothesisDraft:
    """A hypothesis that one condition explains why two results disagree."""
    found = _explaining_key(analysis)
    if found is None:
        raise InvalidInputError(
            "no condition stated by either paper could explain this pair; write the hypothesis "
            "by hand"
        )
    key, row, how = found
    label = key.replace("_", " ")
    left = (row.get("a") or {}).get("value") or "not reported"
    right = (row.get("b") or {}).get("value") or "not reported"
    if (row.get("a") or {}).get("value") is None:
        # Predict towards the stated value, from the side that states it.
        a, b, left, right = b, a, right, left
    subject = a.subject_name or "the method"
    m = a.metric_name
    value_a = _with_unit(a.value_text, a.unit)
    value_b = _with_unit(b.value_text, b.unit)
    title_a, title_b = a.paper_title, b.paper_title
    tolerance = f"{RELATIVE_TOLERANCE * 100:.0f}%"
    others = [c for c in b.conditions if c.has_value and c.key != key]
    planned = [PlannedCondition(c.key, c.value_text or "", c.unit) for c in others]
    planned.append(PlannedCondition(key, left))
    kept = "; ".join(f"{c.key.replace('_', ' ')} {_describe(c)}" for c in others)
    hedge = {
        "differs": "",
        "inferred": " (inferred by extraction, not stated)",
        "one_sided": f" ({title_b} does not state it)",
    }[how]
    return HypothesisDraft(
        statement=(
            f"The {m} values reported for {subject} in {title_a} ({value_a}) and in {title_b} "
            f"({value_b}) differ because of the {label}: {left} against {right}{hedge}."
        ),
        motivation=(
            f"{title_a} and {title_b} report different {m} for {subject}. The conflict "
            f"assessment lists the {label} as a condition that could explain the difference."
        ),
        null_hypothesis=(
            f"With the {label} held equal, the {m} of {subject} still differs by more than "
            f"{tolerance} between the two settings."
        ),
        predicted_observation=(
            f"Measured with the {label} set to {left}, under the other conditions of {title_b}, "
            f"{subject} reaches a {m} within {tolerance} of {value_a}."
        ),
        assumptions=(
            f"The other conditions of {title_b} are as the paper reports them.",
            "Both values were read correctly from the papers.",
        ),
        criteria=(
            (
                f"{m} of {subject} under the conditions of {title_b} with the {label} set to "
                f"{left}",
                f"Rejected if the measured value differs from {value_a} by more than "
                f"{tolerance}, or by more than the reported uncertainty when one is given.",
            ),
        ),
        experiment=ExperimentDraft(
            design_summary=(
                f"Repeat the {title_b} evaluation of {subject}, changing only the {label} to "
                f"{left}."
            ),
            datasets=tuple(
                {"name": name, "version": None}
                for name in dict.fromkeys(filter(None, (_dataset(a), _dataset(b))))
            ),
            metrics=({"name": m, "protocol": _protocol(m)},),
            controls=(
                f"Keep every other condition of {title_b}: {kept}."
                if kept
                else f"Keep every other condition of {title_b} and report each one.",
            ),
            seeds=DEFAULT_SEEDS,
            planned_conditions=tuple(planned),
            baseline_results=(a.result_id, b.result_id),
        ),
        evidence=(
            EvidenceDraft(EvidenceRole.SUPPORT, a.result_id, f"{title_a} reports {value_a}."),
            EvidenceDraft(EvidenceRole.CONTEXT, b.result_id, f"{title_b} reports {value_b}."),
        ),
        basis={
            "kind": "conflict",
            "drafter": TEMPLATE_DRAFTER,
            "conflict_assessment_id": str(assessment_id),
            "explaining_condition": key,
            "how": how,
        },
    )
