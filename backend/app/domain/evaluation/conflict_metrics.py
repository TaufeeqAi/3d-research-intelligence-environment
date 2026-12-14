"""Contradiction metrics (Metric Definitions §8), computed by code against adjudicated pairs.

Two outputs of the system are scored, each where a person meets it:

* **Detection.** The pairs the conflict rules propose for a project, which discovery writes as
  candidates, with the type the rules propose. A pair is *flagged* when that type is not
  ``no_conflict``. Conflict precision and recall score these.
* **Assessment.** The analysis of each gold pair whose two sides are found in the project, as
  a person gets it by opening an assessment of the two (requirement D1). Conflict-type
  accuracy, its confusion matrix and condition comparison accuracy score these.

Three details the definitions leave open are fixed here and nowhere else:

* Precision is closed-world, as defined: a flagged pair that the gold set does not name counts
  as false. Such pairs are listed so that annotators can label them. Precision over the
  flagged pairs the gold set names is reported beside it and never gates.
* A gold side that cannot be found in the project is reported, and its pair counts as missed
  for recall; it is never dropped. Such a pair has no system type, so it is outside type and
  condition accuracy, and their denominators show it.
* The condition comparison F1 of a pair where neither the system nor the gold lists a
  differing key is 1.
"""

import sys
from collections import Counter, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.domain.analysis.conflicts import (
    ClaimSide,
    ResultSide,
    Side,
    analyse,
    detect,
)
from app.domain.analysis.models import pair_key
from app.domain.common.text import normalize_text
from app.domain.evaluation.conflict_pairs import GoldConflictPair, GoldSide
from app.domain.evaluation.retrieval_metrics import RESAMPLES, bootstrap_mean
from app.domain.extraction.verification import name_key
from app.domain.vocabulary import ConflictType

METRICS = (
    "conflict_precision",
    "conflict_precision_annotated",
    "conflict_recall",
    "conflict_type_accuracy",
    "condition_comparison_accuracy",
)
# Metric Definitions §8: false contradictions are a critical risk.
GATING = ("conflict_precision",)


# ---------------------------------------------------------------------------- alignment
@dataclass(frozen=True, slots=True)
class Names:
    """The names an entity goes by (canonical name and aliases, merged entities included),
    by the entity they resolve to, as name keys."""

    by_entity: Mapping[UUID, frozenset[str]]

    def means(self, entity_id: UUID | None, shown: str | None, name: str) -> bool:
        """Whether ``name`` names the entity (or, without one, equals the name shown)."""
        key = name_key(name)
        if entity_id is not None and key in self.by_entity.get(entity_id, frozenset()):
            return True
        return shown is not None and name_key(shown) == key

    def same(self, first: str, second: str) -> bool:
        """Whether two names are one name, or two names of the same entity."""
        a, b = name_key(first), name_key(second)
        return a == b or any(a in keys and b in keys for keys in self.by_entity.values())


@dataclass(frozen=True, slots=True)
class Alignment:
    side: Side | None
    reason: str | None = None


def _text_key(value: str) -> str:
    return normalize_text(value).casefold()


def _result_matches(gold: GoldSide, row: ResultSide, names: Names) -> bool:
    if gold.metric is None or not names.means(row.metric_id, row.metric_name, gold.metric):
        return False
    if row.value_numeric is None or row.value_numeric != gold.numeric:
        return False
    if gold.subject is not None and not names.means(row.subject_id, row.subject_name, gold.subject):
        return False
    if gold.dataset is not None:
        dataset = row.condition("dataset")
        if dataset is None or not dataset.has_value:
            return False
        if not names.same(dataset.value_text or "", gold.dataset):
            return False
    return True


def align_side(
    gold: GoldSide,
    version_id: UUID | None,
    results: Sequence[ResultSide],
    claims: Sequence[ClaimSide],
    names: Names,
) -> Alignment:
    """The claim or result of the project that a gold side names, or why there is none."""
    if version_id is None:
        return Alignment(None, "paper version not in this project")
    if gold.side_type == "result":
        found: list[Side] = [
            row
            for row in results
            if row.paper_version_id == version_id and _result_matches(gold, row, names)
        ]
        none, many = (
            "no current result of the paper version has this metric and value",
            "results match; name the method or the dataset in the gold side",
        )
    else:
        text = _text_key(gold.exact_text)
        found = [
            claim
            for claim in claims
            if claim.paper_version_id == version_id
            and (text in _text_key(claim.proposition) or _text_key(claim.proposition) in text)
        ]
        none, many = (
            "no current claim of the paper version states this text",
            "claims match; quote more of the sentence in the gold side",
        )
    if not found:
        return Alignment(None, none)
    if len(found) > 1:
        return Alignment(None, f"{len(found)} {many}")
    return Alignment(found[0])


# ------------------------------------------------------------------------------ scoring
def condition_f1(system: frozenset[str], gold: frozenset[str]) -> float:
    """F1 of the system's differing condition keys against the gold differing keys."""
    if not system and not gold:
        return 1.0
    overlap = len(system & gold)
    if overlap == 0:
        return 0.0
    precision, recall = overlap / len(system), overlap / len(gold)
    return 2 * precision * recall / (precision + recall)


def _kind(a: Side, b: Side) -> str:
    names = sorted("result" if isinstance(side, ResultSide) else "claim" for side in (a, b))
    return "-".join(names)


@dataclass(frozen=True, slots=True)
class FlaggedPair:
    """A pair the rules proposed with a type other than ``no_conflict``."""

    key: str
    kind: str
    system_type: ConflictType
    labels: tuple[str, str]
    gold_pair_id: str | None = None
    gold_type: ConflictType | None = None

    @property
    def true(self) -> bool:
        return self.gold_type is not None and self.gold_type is not ConflictType.NO_CONFLICT

    def as_json(self) -> dict[str, Any]:
        return {
            "pair_key": self.key,
            "kind": self.kind,
            "system_type": self.system_type.value,
            "side_a": self.labels[0],
            "side_b": self.labels[1],
            "gold_pair_id": self.gold_pair_id,
            "gold_type": self.gold_type.value if self.gold_type else None,
        }


@dataclass(frozen=True, slots=True)
class PairOutcome:
    """What the system did with one gold pair."""

    pair_id: str
    kind: str
    gold_type: ConflictType
    gold_differing: frozenset[str]
    unaligned: tuple[tuple[str, str], ...]  # (side letter, reason)
    side_ids: tuple[str, str] | None = None
    detected: bool = False
    flagged: bool = False
    system_type: ConflictType | None = None
    system_differing: frozenset[str] | None = None

    @property
    def aligned(self) -> bool:
        return not self.unaligned

    @property
    def gold_conflict(self) -> bool:
        return self.gold_type is not ConflictType.NO_CONFLICT

    @property
    def type_correct(self) -> bool | None:
        return None if self.system_type is None else self.system_type is self.gold_type

    @property
    def condition_f1(self) -> float | None:
        if self.system_differing is None:
            return None
        return condition_f1(self.system_differing, self.gold_differing)

    def as_json(self) -> dict[str, Any]:
        f1 = self.condition_f1
        return {
            "pair_id": self.pair_id,
            "kind": self.kind,
            "gold_type": self.gold_type.value,
            "aligned": self.aligned,
            "unaligned": [{"side": side, "reason": reason} for side, reason in self.unaligned],
            "side_ids": list(self.side_ids) if self.side_ids else None,
            "detected": self.detected,
            "flagged": self.flagged,
            "system_type": self.system_type.value if self.system_type else None,
            "type_correct": self.type_correct,
            "gold_differing": sorted(self.gold_differing),
            "system_differing": (
                sorted(self.system_differing) if self.system_differing is not None else None
            ),
            "condition_f1": round(f1, 4) if f1 is not None else None,
        }


@dataclass(frozen=True, slots=True)
class Scoring:
    outcomes: tuple[PairOutcome, ...]
    flagged: tuple[FlaggedPair, ...]
    pairs_proposed: int
    results_considered: int
    claims_considered: int


def score_pairs(
    gold_pairs: Sequence[GoldConflictPair],
    versions: Mapping[str, UUID],
    results: Sequence[ResultSide],
    claims: Sequence[ClaimSide],
    names: Names,
) -> Scoring:
    """Run detection over the project's sides and score it, and the assessment of every gold
    pair, against the gold labels. ``versions`` maps content hashes to the project's paper
    versions."""
    detection = detect(results, claims, limit=sys.maxsize)
    proposed: dict[str, tuple[Side, Side, ConflictType]] = {}
    for a, b in detection.pairs:
        proposed[pair_key(a.ref, b.ref)] = (a, b, analyse(a, b).proposed_type)

    outcomes: list[PairOutcome] = []
    gold_by_key: dict[str, GoldConflictPair] = {}
    for gold in gold_pairs:
        first = align_side(
            gold.side_a, versions.get(gold.side_a.paper_version.sha256), results, claims, names
        )
        second = align_side(
            gold.side_b, versions.get(gold.side_b.paper_version.sha256), results, claims, names
        )
        unaligned = tuple(
            (letter, alignment.reason or "not found")
            for letter, alignment in (("a", first), ("b", second))
            if alignment.side is None
        )
        if first.side is None or second.side is None:
            outcomes.append(
                PairOutcome(
                    gold.pair_id, gold.kind, gold.conflict_type, gold.differing_keys, unaligned
                )
            )
            continue
        a, b = first.side, second.side
        key = pair_key(a.ref, b.ref)
        clash = (
            "both sides name the same item"
            if a.ref == b.ref
            else f"the same pair as {gold_by_key[key].pair_id}"
            if key in gold_by_key
            else None
        )
        if clash is not None:
            outcomes.append(
                PairOutcome(
                    gold.pair_id, gold.kind, gold.conflict_type, gold.differing_keys,
                    (("b", clash),),
                )
            )  # fmt: skip
            continue
        gold_by_key[key] = gold
        analysis = analyse(a, b)
        found = proposed.get(key)
        outcomes.append(
            PairOutcome(
                pair_id=gold.pair_id,
                kind=gold.kind,
                gold_type=gold.conflict_type,
                gold_differing=gold.differing_keys,
                unaligned=(),
                side_ids=(str(a.ref.side_id), str(b.ref.side_id)),
                detected=found is not None,
                flagged=found is not None and found[2] is not ConflictType.NO_CONFLICT,
                system_type=analysis.proposed_type,
                system_differing=frozenset(row["key"] for row in analysis.differing),
            )
        )

    flagged: list[FlaggedPair] = []
    for key, (a, b, proposed_type) in proposed.items():
        if proposed_type is ConflictType.NO_CONFLICT:
            continue
        named = gold_by_key.get(key)
        flagged.append(
            FlaggedPair(
                key=key,
                kind=_kind(a, b),
                system_type=proposed_type,
                labels=(a.label, b.label),
                gold_pair_id=named.pair_id if named else None,
                gold_type=named.conflict_type if named else None,
            )
        )
    return Scoring(
        outcomes=tuple(outcomes),
        flagged=tuple(flagged),
        pairs_proposed=len(proposed),
        results_considered=len(results),
        claims_considered=len(claims),
    )


# ------------------------------------------------------------------------------- report
def rate(values: Sequence[bool], *, resamples: int = RESAMPLES) -> dict[str, Any]:
    """A share with its numerator, denominator and bootstrap 95% interval (§1.2)."""
    estimate = bootstrap_mean([1.0 if value else 0.0 for value in values], resamples=resamples)
    return {
        "numerator": sum(1 for value in values if value),
        "denominator": len(values),
        "estimate": estimate.as_json() if estimate else None,
    }


def _mean(values: Sequence[float], *, resamples: int) -> dict[str, Any]:
    estimate = bootstrap_mean(values, resamples=resamples)
    return {"denominator": len(values), "estimate": estimate.as_json() if estimate else None}


def _metrics(
    outcomes: Sequence[PairOutcome], flagged: Sequence[FlaggedPair], *, resamples: int
) -> dict[str, dict[str, Any]]:
    assessed = [outcome for outcome in outcomes if outcome.system_type is not None]
    return {
        "conflict_precision": rate([pair.true for pair in flagged], resamples=resamples),
        "conflict_precision_annotated": rate(
            [pair.true for pair in flagged if pair.gold_pair_id], resamples=resamples
        ),
        "conflict_recall": rate(
            [outcome.flagged for outcome in outcomes if outcome.gold_conflict],
            resamples=resamples,
        ),
        "conflict_type_accuracy": rate(
            [bool(outcome.type_correct) for outcome in assessed], resamples=resamples
        ),
        "condition_comparison_accuracy": _mean(
            [outcome.condition_f1 or 0.0 for outcome in assessed], resamples=resamples
        ),
    }


def confusion(outcomes: Sequence[PairOutcome]) -> dict[str, dict[str, int]]:
    """Gold type against the system type, over the pairs the system assessed."""
    table: dict[str, Counter[str]] = defaultdict(Counter)
    for outcome in outcomes:
        if outcome.system_type is not None:
            table[outcome.gold_type.value][outcome.system_type.value] += 1
    return {gold: dict(sorted(row.items())) for gold, row in sorted(table.items())}


def report(scoring: Scoring, *, resamples: int = RESAMPLES) -> dict[str, Any]:
    outcomes, flagged = scoring.outcomes, scoring.flagged
    kinds = sorted({outcome.kind for outcome in outcomes} | {pair.kind for pair in flagged})
    return {
        "pairs_scored": len(outcomes),
        "pairs_aligned": sum(1 for outcome in outcomes if outcome.aligned),
        "gold_conflicts": sum(1 for outcome in outcomes if outcome.gold_conflict),
        "detection": {
            "results_considered": scoring.results_considered,
            "claims_considered": scoring.claims_considered,
            "pairs_proposed": scoring.pairs_proposed,
            "pairs_flagged": len(flagged),
            "flagged_outside_gold": sum(1 for pair in flagged if pair.gold_pair_id is None),
        },
        "metrics": _metrics(outcomes, flagged, resamples=resamples),
        "gating": list(GATING),
        "confusion": confusion(outcomes),
        "slices": {
            "kind": {
                kind: _metrics(
                    [outcome for outcome in outcomes if outcome.kind == kind],
                    [pair for pair in flagged if pair.kind == kind],
                    resamples=resamples,
                )
                for kind in kinds
            }
        },
        "unaligned": [
            {"pair_id": outcome.pair_id, "side": side, "reason": reason}
            for outcome in outcomes
            for side, reason in outcome.unaligned
        ],
        "pairs": [outcome.as_json() for outcome in outcomes],
        "flagged": [pair.as_json() for pair in flagged],
    }
