"""Hypothesis metrics computed by code (Metric Definitions §9).

* **Structural validity**: the share of generated hypotheses with a null hypothesis (or the
  reason none applies), a predicted observation, at least one falsification criterion, a
  coverage record and a recorded counter-evidence search. These are the requirements of review
  (invariant I8), so the check is the one review applies. Target 100%; gating.
* **Coverage disclosure rate**: the share of gap analyses and generated hypotheses whose output
  states the searched scope, which code checks as a coverage record that exists and says what
  it covered. Target 100%; gating. Whether the disclosure is shown to the user is a human
  spot-check, not computed here.

Rubric scores (novelty, falsifiability, feasibility, evidence support) are a human judgement
and are not computed here. Hypotheses a researcher wrote are reported beside the generated ones
and never gate: a draft a person is still writing is allowed to be incomplete.
"""

from collections import Counter
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.domain.analysis.hypotheses import REVIEW_REQUIREMENTS, missing_for_review
from app.domain.analysis.models import CoverageRecord, Hypothesis
from app.domain.evaluation.conflict_metrics import rate
from app.domain.evaluation.retrieval_metrics import RESAMPLES
from app.domain.vocabulary import HypothesisOrigin, HypothesisStatus

TARGET = 1.0
GATING = ("structural_validity", "coverage_disclosure")


def discloses_scope(coverage: CoverageRecord | None) -> bool:
    """Whether a coverage record states what was searched and what was not."""
    return coverage is not None and bool(coverage.limitations.strip())


@dataclass(frozen=True, slots=True)
class HypothesisCheck:
    hypothesis_id: UUID
    origin: HypothesisOrigin
    status: HypothesisStatus
    missing: tuple[str, ...]
    scope_disclosed: bool

    @property
    def generated(self) -> bool:
        return self.origin is HypothesisOrigin.SYSTEM_GENERATED

    @property
    def valid(self) -> bool:
        return not self.missing

    def as_json(self) -> dict[str, Any]:
        return {
            "hypothesis_id": str(self.hypothesis_id),
            "origin": self.origin.value,
            "status": self.status.value,
            "valid": self.valid,
            "missing": list(self.missing),
            "scope_disclosed": self.scope_disclosed,
        }


def check_hypothesis(
    hypothesis: Hypothesis, criteria: int, coverage: CoverageRecord | None
) -> HypothesisCheck:
    missing = list(missing_for_review(hypothesis, criteria))
    # A coverage id that resolves to nothing is not a coverage record.
    if hypothesis.coverage_record_id is not None and coverage is None:
        missing.append("coverage_record")
    return HypothesisCheck(
        hypothesis_id=hypothesis.id,
        origin=hypothesis.origin,
        status=hypothesis.status,
        missing=tuple(key for key in REVIEW_REQUIREMENTS if key in missing),
        scope_disclosed=discloses_scope(coverage),
    )


@dataclass(frozen=True, slots=True)
class GapCheck:
    run_id: UUID
    scope_disclosed: bool
    reason: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "run_id": str(self.run_id),
            "scope_disclosed": self.scope_disclosed,
            "reason": self.reason,
        }


def check_gap_analysis(
    run_id: UUID, outputs: Mapping[str, Any] | None, coverage: CoverageRecord | None
) -> GapCheck:
    if not outputs or not outputs.get("coverage_record_id"):
        return GapCheck(run_id, False, "the analysis records no coverage")
    if coverage is None:
        return GapCheck(run_id, False, "the coverage record it names does not exist")
    if not outputs.get("scope") or not discloses_scope(coverage):
        return GapCheck(run_id, False, "the output does not state the searched scope")
    return GapCheck(run_id, True)


def _target(rated: dict[str, Any]) -> dict[str, Any]:
    estimate = rated["estimate"]
    return {
        **rated,
        "target": TARGET,
        "meets_target": None if estimate is None else rated["numerator"] == rated["denominator"],
    }


def report(
    hypotheses: Sequence[HypothesisCheck],
    gaps: Sequence[GapCheck],
    *,
    draft_runs: Mapping[str, int] | None = None,
    resamples: int = RESAMPLES,
) -> dict[str, Any]:
    generated = [check for check in hypotheses if check.generated]
    written = [check for check in hypotheses if not check.generated]
    failures = Counter(key for check in generated for key in check.missing)
    by_status: dict[str, dict[str, int]] = {}
    for check in generated:
        row = by_status.setdefault(check.status.value, {"hypotheses": 0, "valid": 0})
        row["hypotheses"] += 1
        row["valid"] += int(check.valid)
    disclosures = [*(gap.scope_disclosed for gap in gaps), *(c.scope_disclosed for c in generated)]
    return {
        "generated_hypotheses": len(generated),
        "researcher_hypotheses": len(written),
        "gap_analyses": len(gaps),
        "metrics": {
            "structural_validity": _target(
                rate([check.valid for check in generated], resamples=resamples)
            ),
            "coverage_disclosure": _target(rate(disclosures, resamples=resamples)),
        },
        "gating": list(GATING),
        "slices": {
            "coverage_disclosure": {
                "gap_analyses": rate([gap.scope_disclosed for gap in gaps], resamples=resamples),
                "generated_hypotheses": rate(
                    [check.scope_disclosed for check in generated], resamples=resamples
                ),
            },
            "structural_validity_by_status": dict(sorted(by_status.items())),
            # Reported, never gating: a researcher's draft may be unfinished.
            "researcher_hypotheses": rate([check.valid for check in written], resamples=resamples),
        },
        "requirement_failures": {key: failures[key] for key in REVIEW_REQUIREMENTS},
        "draft_runs": dict(sorted((draft_runs or {}).items())),
        "invalid": [check.as_json() for check in generated if not check.valid],
        "undisclosed": [
            *(gap.as_json() for gap in gaps if not gap.scope_disclosed),
            *(check.as_json() for check in generated if not check.scope_disclosed),
        ],
    }
