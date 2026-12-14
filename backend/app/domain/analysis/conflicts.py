"""Finding claims and results that may disagree, and analysing a pair (workflow D).

A conflict is never asserted by this code. It proposes pairs worth a reviewer's time and, for
each pair, lists the conditions that match, differ or are unknown, a proposed conflict type and
the alternative explanations a reviewer should rule out. The reviewer decides (requirement D4).
False conflicts are the critical risk (Metric Definitions §8), so every rule here leans towards
"insufficient evidence" when the papers do not state enough to tell.

Detection (``conflict-rules-1``):

* **Results**: the same metric for the same method in two papers, with numbers that differ by
  more than 1%, unless the two results name different datasets.
* **Claims**: two claims from different sources that name the same method, model or task and
  point in opposite directions ("improves" against "does not improve").

Proposed type for two results, first rule that applies:

1. different metrics: ``different_scope``;
2. different methods: ``no_conflict``, because a difference between two methods is a
   comparison, not a disagreement;
3. different datasets: ``different_scope``;
4. numbers within 1% of each other: ``no_conflict``;
5. a key condition stated on both sides with different values: ``conditional``;
6. both report an uncertainty and the intervals overlap: ``statistical_uncertainty``;
7. a key condition not stated, only inferred, on either side: ``insufficient_evidence``;
8. a non-key condition differs (training data, model size): ``methodological``;
9. otherwise: ``direct_empirical``.

For two claims: ``no_conflict`` unless they point in opposite directions, ``different_scope``
when a stated setting differs, otherwise ``insufficient_evidence``: claims carry too few
measured conditions for code to say more. A claim against a result is left to a person.
"""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from enum import StrEnum
from itertools import combinations
from typing import Any
from uuid import UUID

from app.domain.analysis.comparability import (
    HORIZON_KEYS,
    STATED_SOURCES,
    MetricFamily,
    ReportedResult,
    StatedCondition,
    compare,
    key_conditions,
    metric_family,
    normalize_value,
)
from app.domain.analysis.models import ConflictAnalysisRecord, SideRef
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

CONFLICT_RULES_VERSION = "conflict-rules-1"
# Numbers closer than this, relative to the larger one, are taken to agree.
RELATIVE_TOLERANCE = Decimal("0.01")
MAX_CANDIDATES = 200
# Conditions that say what a result or claim is about, rather than how it was measured.
SETTING_KEYS = ("dataset", "benchmark", "task", "environment_suite")
# Entities two claims must share to be about the same thing.
_SUBJECT_TYPES = frozenset({EntityType.METHOD, EntityType.MODEL, EntityType.TASK})
_UNCERTAINTY = re.compile(
    r"(?P<value>-?\d+(?:\.\d+)?)\s*(?:±|\+/-|\+-)\s*(?P<spread>\d+(?:\.\d+)?)"
)


# ------------------------------------------------------------------------------------ sides
@dataclass(frozen=True, slots=True)
class SideCondition:
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource
    evidence_span_id: UUID | None = None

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

    def as_json(self) -> dict[str, Any]:
        return {
            "value": self.value_text,
            "unit": self.unit,
            "source": self.value_source.value,
            "evidence_span_id": str(self.evidence_span_id) if self.evidence_span_id else None,
        }


@dataclass(frozen=True, slots=True)
class ResultSide:
    result_id: UUID
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    metric_id: UUID
    metric_name: str
    subject_id: UUID | None
    subject_name: str | None
    value_text: str
    value_numeric: Decimal | None
    unit: str | None
    direction: MetricDirection
    value_origin: ValueOrigin
    review_status: ReviewStatus
    conditions_accepted: bool
    conditions: tuple[SideCondition, ...]
    evidence_span_ids: tuple[UUID, ...]

    @property
    def ref(self) -> SideRef:
        return SideRef(ConflictSideType.RESULT, self.result_id)

    @property
    def source(self) -> str:
        return f"paper:{self.paper_id}"

    @property
    def label(self) -> str:
        unit = f" {self.unit}" if self.unit else ""
        subject = self.subject_name or "Method not named"
        return f"{subject}: {self.metric_name} {self.value_text}{unit}"

    def condition(self, key: str) -> SideCondition | None:
        return next((c for c in self.conditions if c.key == key), None)

    @property
    def reported(self) -> ReportedResult:
        return ReportedResult(
            metric_id=self.metric_id,
            metric_name=self.metric_name,
            value_origin=self.value_origin,
            conditions={
                c.key: StatedCondition(c.value_text, c.unit, c.value_source)
                for c in self.conditions
            },
            conditions_accepted=self.conditions_accepted,
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "type": ConflictSideType.RESULT.value,
            "id": str(self.result_id),
            "label": self.label,
            "paper_id": str(self.paper_id),
            "paper_title": self.paper_title,
            "paper_version_id": str(self.paper_version_id),
            "version_label": self.version_label,
            "metric": self.metric_name,
            "subject": self.subject_name,
            "value_text": self.value_text,
            "unit": self.unit,
            "direction": self.direction.value,
            "value_origin": self.value_origin.value,
            "review_status": self.review_status.value,
            "conditions_accepted": self.conditions_accepted,
        }


@dataclass(frozen=True, slots=True)
class NamedEntity:
    entity_id: UUID
    name: str
    entity_type: EntityType


@dataclass(frozen=True, slots=True)
class ClaimSide:
    claim_id: UUID
    # None for a claim a researcher asserted in the project.
    paper_id: UUID | None
    paper_title: str | None
    paper_version_id: UUID | None
    version_label: str | None
    claim_type: ClaimType
    proposition: str
    epistemic_status: EpistemicStatus
    qualifiers: tuple[str, ...]
    review_status: ReviewStatus
    entities: tuple[NamedEntity, ...]
    conditions: tuple[SideCondition, ...]
    evidence_span_ids: tuple[UUID, ...]

    @property
    def ref(self) -> SideRef:
        return SideRef(ConflictSideType.CLAIM, self.claim_id)

    @property
    def source(self) -> str:
        return f"paper:{self.paper_id}" if self.paper_id else f"claim:{self.claim_id}"

    @property
    def label(self) -> str:
        return self.proposition

    @property
    def stance(self) -> Stance:
        return stance(self.proposition, self.claim_type)

    def condition(self, key: str) -> SideCondition | None:
        return next((c for c in self.conditions if c.key == key), None)

    def as_json(self) -> dict[str, Any]:
        return {
            "type": ConflictSideType.CLAIM.value,
            "id": str(self.claim_id),
            "label": self.label,
            "paper_id": str(self.paper_id) if self.paper_id else None,
            "paper_title": self.paper_title,
            "paper_version_id": str(self.paper_version_id) if self.paper_version_id else None,
            "version_label": self.version_label,
            "claim_type": self.claim_type.value,
            "epistemic_status": self.epistemic_status.value,
            "qualifiers": list(self.qualifiers),
            "review_status": self.review_status.value,
            "stance": self.stance.value,
            "entities": [entity.name for entity in self.entities],
        }


type Side = ResultSide | ClaimSide


# ----------------------------------------------------------------------------------- stance
class Stance(StrEnum):
    POSITIVE = "positive"
    NEGATIVE = "negative"
    NEUTRAL = "neutral"


_NEGATIVE = re.compile(
    r"\b(?:(?:does|do|did|is|are|was|were)\s*n[o']t\s+(?:\w+\s+)?"
    r"(?:improv\w*|help\w*|benefit\w*|outperform\w*|reduc\w*|increas\w*|boost\w*|matter\w*)|"
    r"fail(?:s|ed)?\s+to|no\s+(?:significant\s+|clear\s+|measurable\s+)?"
    r"(?:improvement|benefit|gain|advantage|effect|difference)s?|"
    r"not\s+(?:improv\w*|help\w*|better)|worse|degrad\w*|hurts?|harms?|"
    r"underperform\w*|inferior|no\s+better|decreases?\s+(?:the\s+)?(?:quality|performance|accuracy))\b",
    re.IGNORECASE,
)
_POSITIVE = re.compile(
    r"\b(?:improv\w*|outperform\w*|better|superior|surpass\w*|benefit\w*|helps?|boosts?|"
    r"gains?|increases?\s+(?:the\s+)?(?:quality|performance|accuracy)|"
    r"reduces?\s+(?:the\s+)?(?:error|drift|blur)|state[- ]of[- ]the[- ]art)\b",
    re.IGNORECASE,
)


def stance(text: str, claim_type: ClaimType | None = None) -> Stance:
    """Whether a claim says something helps, does not help, or neither.

    Negations are read first, so "does not improve" is negative and not positive.
    """
    if claim_type is ClaimType.NEGATIVE_RESULT or _NEGATIVE.search(text):
        return Stance.NEGATIVE
    if _POSITIVE.search(text):
        return Stance.POSITIVE
    return Stance.NEUTRAL


# -------------------------------------------------------------------------------- detection
@dataclass(frozen=True, slots=True)
class Detection:
    pairs: tuple[tuple[Side, Side], ...]
    truncated: bool
    counts: Mapping[str, int]


def _relative_difference(a: Decimal, b: Decimal) -> Decimal:
    larger = max(abs(a), abs(b))
    if larger == 0:
        return Decimal(0)
    return abs(a - b) / larger


def _setting(side: Side, key: str) -> SideCondition | None:
    condition = side.condition(key)
    return condition if condition is not None and condition.has_value else None


def _settings_differ(a: Side, b: Side) -> str | None:
    """A setting both sides name with different values (stated or not)."""
    for key in SETTING_KEYS:
        left, right = _setting(a, key), _setting(b, key)
        if left is not None and right is not None and left.normalized != right.normalized:
            return key
    return None


def result_candidates(rows: Sequence[ResultSide]) -> list[tuple[ResultSide, ResultSide]]:
    groups: dict[tuple[UUID, UUID], list[ResultSide]] = defaultdict(list)
    for row in rows:
        if row.subject_id is not None and row.value_numeric is not None:
            groups[(row.metric_id, row.subject_id)].append(row)
    pairs: list[tuple[ResultSide, ResultSide]] = []
    for group in groups.values():
        for a, b in combinations(sorted(group, key=lambda r: str(r.result_id)), 2):
            if a.paper_id == b.paper_id or _settings_differ(a, b) is not None:
                continue
            if (
                a.value_numeric is not None
                and b.value_numeric is not None
                and _relative_difference(a.value_numeric, b.value_numeric) > RELATIVE_TOLERANCE
            ):
                pairs.append((a, b))
    return pairs


def _subjects(claim: ClaimSide) -> set[UUID]:
    return {e.entity_id for e in claim.entities if e.entity_type in _SUBJECT_TYPES}


def claim_candidates(claims: Sequence[ClaimSide]) -> list[tuple[ClaimSide, ClaimSide]]:
    directed = [c for c in claims if c.stance is not Stance.NEUTRAL and _subjects(c)]
    pairs: list[tuple[ClaimSide, ClaimSide]] = []
    for a, b in combinations(sorted(directed, key=lambda c: str(c.claim_id)), 2):
        if a.source == b.source or a.stance is b.stance:
            continue
        if _subjects(a) & _subjects(b):
            pairs.append((a, b))
    return pairs


def detect(
    results: Sequence[ResultSide], claims: Sequence[ClaimSide], *, limit: int = MAX_CANDIDATES
) -> Detection:
    """Pairs worth a reviewer's time, results first, at most ``limit``."""
    found_results = result_candidates(results)
    found_claims = claim_candidates(claims)
    pairs: list[tuple[Side, Side]] = [*found_results, *found_claims]
    return Detection(
        pairs=tuple(pairs[:limit]),
        truncated=len(pairs) > limit,
        counts={
            "results_considered": len(results),
            "claims_considered": len(claims),
            "result_pairs": len(found_results),
            "claim_pairs": len(found_claims),
        },
    )


# --------------------------------------------------------------------------------- analysis
@dataclass(frozen=True, slots=True)
class _Explanation:
    kind: str
    text: str
    spans: tuple[UUID, ...] = ()
    key: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "kind": self.kind,
            "text": self.text,
            "key": self.key,
            "evidence_span_ids": [str(span) for span in dict.fromkeys(self.spans)],
        }


def _value(condition: SideCondition | None) -> dict[str, Any] | None:
    return condition.as_json() if condition is not None else None


def _describe(condition: SideCondition | None) -> str:
    if condition is None or not condition.has_value:
        return "not reported"
    unit = f" {condition.unit}" if condition.unit else ""
    return f"{condition.value_text}{unit}"


def _paper(side: Side, letter: str) -> str:
    title = side.paper_title or "the researcher's own claim"
    return f"{letter.upper()} ({title})"


def _spans(*conditions: SideCondition | None) -> tuple[UUID, ...]:
    return tuple(c.evidence_span_id for c in conditions if c is not None and c.evidence_span_id)


@dataclass(slots=True)
class _Conditions:
    matching: list[dict[str, Any]]
    differing: list[dict[str, Any]]
    unknown: list[dict[str, Any]]
    explanations: list[_Explanation]
    stated_key_differences: list[str]
    unknown_keys: list[str]
    non_key_differences: list[str]


def _compare_conditions(a: Side, b: Side, keys: Sequence[str], *, confirmed: bool) -> _Conditions:
    """Group the conditions of two sides. ``keys`` are the key conditions, in order."""
    out = _Conditions([], [], [], [], [], [], [])
    names = list(
        dict.fromkeys([*keys, *(c.key for c in a.conditions), *(c.key for c in b.conditions)])
    )
    for key in names:
        left, right = a.condition(key), b.condition(key)
        is_key = key in keys
        row = {"key": key, "key_condition": is_key, "a": _value(left), "b": _value(right)}
        if left is not None and right is not None and left.stated and right.stated:
            if left.normalized == right.normalized:
                out.matching.append({**row, "confirmed": confirmed})
            else:
                out.differing.append(row)
                if is_key:
                    out.stated_key_differences.append(key)
                else:
                    out.non_key_differences.append(key)
                out.explanations.append(
                    _Explanation(
                        "condition_differs" if is_key else "non_key_difference",
                        f"{key.replace('_', ' ').capitalize()} differs: {_describe(left)} in "
                        f"{_paper(a, 'a')}, {_describe(right)} in {_paper(b, 'b')}.",
                        _spans(left, right),
                        key,
                    )
                )
            continue
        if not is_key:
            continue  # a non-key condition one side does not state decides nothing
        inferred_difference = (
            left is not None and right is not None and left.has_value and right.has_value
            and left.normalized != right.normalized
        )  # fmt: skip
        out.unknown.append({**row, "inferred_difference": inferred_difference})
        out.unknown_keys.append(key)
        if inferred_difference:
            out.explanations.append(
                _Explanation(
                    "inferred_difference",
                    f"The {key.replace('_', ' ')} was inferred, not stated, and the inferred "
                    f"values differ: {_describe(left)} against {_describe(right)}.",
                    _spans(left, right),
                    key,
                )
            )
        else:
            missing = [
                _paper(side, letter)
                for side, letter, condition in ((a, "a", left), (b, "b", right))
                if condition is None or not condition.stated
            ]
            out.explanations.append(
                _Explanation(
                    "condition_unknown",
                    f"{' and '.join(missing)} {'do' if len(missing) > 1 else 'does'} not state "
                    f"the {key.replace('_', ' ')}; a difference there could explain the gap.",
                    _spans(left, right),
                    key,
                )
            )
    return out


def _uncertainty(text: str) -> tuple[Decimal, Decimal] | None:
    match = _UNCERTAINTY.search(text)
    if match is None:
        return None
    try:
        return Decimal(match.group("value")), Decimal(match.group("spread"))
    except InvalidOperation:
        return None


@dataclass(frozen=True, slots=True)
class ConflictAnalysis:
    proposed_type: ConflictType
    matching: tuple[dict[str, Any], ...]
    differing: tuple[dict[str, Any], ...]
    unknown: tuple[dict[str, Any], ...]
    explanations: tuple[dict[str, Any], ...]
    details: dict[str, Any]

    def as_record(self) -> ConflictAnalysisRecord:
        return ConflictAnalysisRecord(
            proposed_type=self.proposed_type,
            matching=self.matching,
            differing=self.differing,
            unknown=self.unknown,
            explanations=self.explanations,
            details=self.details,
        )


def _finish(
    proposed: ConflictType,
    conditions: _Conditions,
    explanations: Iterable[_Explanation],
    details: dict[str, Any],
) -> ConflictAnalysis:
    return ConflictAnalysis(
        proposed_type=proposed,
        matching=tuple(conditions.matching),
        differing=tuple(conditions.differing),
        unknown=tuple(conditions.unknown),
        explanations=tuple(e.as_json() for e in explanations),
        details={"rules": CONFLICT_RULES_VERSION, **details},
    )


def _better(a: ResultSide, b: ResultSide) -> str | None:
    if a.value_numeric is None or b.value_numeric is None or a.value_numeric == b.value_numeric:
        return None
    higher = "a" if a.value_numeric > b.value_numeric else "b"
    if a.direction is MetricDirection.HIGHER_IS_BETTER:
        return higher
    if a.direction is MetricDirection.LOWER_IS_BETTER:
        return "b" if higher == "a" else "a"
    return None


def analyse_results(a: ResultSide, b: ResultSide) -> ConflictAnalysis:
    comparability = compare(a.reported, b.reported)
    family = metric_family(a.metric_name)
    keys = list(key_conditions(family, a.metric_name, a.reported.conditions, b.reported.conditions))
    if family is MetricFamily.DISTRIBUTIONAL:
        # Either key fixes the clip (§6.1); the one either side states is the one to compare.
        stated = next(
            (k for k in HORIZON_KEYS if any(_setting(side, k) for side in (a, b))), HORIZON_KEYS[0]
        )
        keys.append(stated)
    confirmed = a.conditions_accepted and b.conditions_accepted
    conditions = _compare_conditions(a, b, keys, confirmed=confirmed)
    extra: list[_Explanation] = []
    details: dict[str, Any] = {
        "sides": {"a": a.as_json(), "b": b.as_json()},
        "comparability": comparability.as_json(),
    }
    if a.value_numeric is not None and b.value_numeric is not None:
        details["relative_difference"] = str(
            _relative_difference(a.value_numeric, b.value_numeric).quantize(Decimal("0.0001"))
        )
        details["better_side"] = _better(a, b)

    for side, letter in ((a, "a"), (b, "b")):
        if side.value_origin is ValueOrigin.COPIED_FROM_CITED_WORK:
            extra.append(
                _Explanation(
                    "copied_value",
                    f"{_paper(side, letter)} copied this number from a cited work instead of "
                    "measuring it; the settings of the original may differ.",
                    side.evidence_span_ids,
                )
            )
        if not side.review_status.is_accepted:
            extra.append(
                _Explanation(
                    "unreviewed_value",
                    f"The value in {_paper(side, letter)} has not been reviewed; it may have "
                    "been read wrongly from the paper (an extraction artifact).",
                    side.evidence_span_ids,
                )
            )

    if a.metric_id != b.metric_id:
        return _finish(
            ConflictType.DIFFERENT_SCOPE,
            conditions,
            [_Explanation("different_metric",
                          f"The results measure different metrics ({a.metric_name}, "
                          f"{b.metric_name}).")],
            details,
        )  # fmt: skip
    if a.subject_id is not None and b.subject_id is not None and a.subject_id != b.subject_id:
        return _finish(
            ConflictType.NO_CONFLICT,
            conditions,
            [_Explanation("different_subject",
                          f"The results are for different methods ({a.subject_name}, "
                          f"{b.subject_name}): a difference between them is a comparison, not "
                          "a disagreement.")],
            details,
        )  # fmt: skip
    setting = _settings_differ(a, b)
    if setting is not None:
        return _finish(
            ConflictType.DIFFERENT_SCOPE,
            conditions,
            [_Explanation(
                "different_setting",
                f"The results are about different {setting.replace('_', ' ')}s: "
                f"{_describe(a.condition(setting))} and {_describe(b.condition(setting))}.",
                _spans(a.condition(setting), b.condition(setting)), setting)],
            details,
        )  # fmt: skip
    if (
        a.value_numeric is not None
        and b.value_numeric is not None
        and _relative_difference(a.value_numeric, b.value_numeric) <= RELATIVE_TOLERANCE
    ):
        return _finish(
            ConflictType.NO_CONFLICT,
            conditions,
            [_Explanation("values_agree", "The two values agree within 1%.")],
            details,
        )
    if conditions.stated_key_differences:
        return _finish(ConflictType.CONDITIONAL, conditions, [*conditions.explanations, *extra],
                       details)  # fmt: skip
    spread_a, spread_b = _uncertainty(a.value_text), _uncertainty(b.value_text)
    if spread_a is not None and spread_b is not None:
        (value_a, error_a), (value_b, error_b) = spread_a, spread_b
        if value_a - error_a <= value_b + error_b and value_b - error_b <= value_a + error_a:
            overlap = _Explanation(
                "uncertainty_overlap",
                f"The reported intervals overlap ({a.value_text} and {b.value_text}).",
                (*a.evidence_span_ids, *b.evidence_span_ids),
            )
            return _finish(
                ConflictType.STATISTICAL_UNCERTAINTY,
                conditions,
                [overlap, *conditions.explanations, *extra],
                details,
            )
    if conditions.unknown_keys:
        return _finish(ConflictType.INSUFFICIENT_EVIDENCE, conditions,
                       [*conditions.explanations, *extra], details)  # fmt: skip
    if conditions.non_key_differences:
        return _finish(ConflictType.METHODOLOGICAL, conditions,
                       [*conditions.explanations, *extra], details)  # fmt: skip
    return _finish(ConflictType.DIRECT_EMPIRICAL, conditions, [*conditions.explanations, *extra],
                   details)  # fmt: skip


def _claim_notes(side: ClaimSide, letter: str) -> list[_Explanation]:
    notes: list[_Explanation] = []
    if side.qualifiers:
        hedges = ", ".join(f"'{q}'" for q in side.qualifiers)
        notes.append(
            _Explanation(
                "hedged_claim",
                f"{_paper(side, letter)} hedges its claim ({hedges}).",
                side.evidence_span_ids,
            )
        )
    if side.epistemic_status is EpistemicStatus.AUTHOR_INTERPRETED:
        notes.append(
            _Explanation(
                "interpretation",
                f"The claim in {_paper(side, letter)} is the authors' interpretation, not a "
                "measured result.",
                side.evidence_span_ids,
            )
        )
    if not side.review_status.is_accepted:
        notes.append(
            _Explanation(
                "unreviewed_claim",
                f"The claim in {_paper(side, letter)} has not been reviewed; its wording may "
                "not match the paper.",
                side.evidence_span_ids,
            )
        )
    return notes


def analyse_claims(a: ClaimSide, b: ClaimSide) -> ConflictAnalysis:
    conditions = _compare_conditions(a, b, list(SETTING_KEYS), confirmed=False)
    # Only settings either claim states matter; unstated ones are not news for claims.
    conditions.unknown = [row for row in conditions.unknown if row["a"] or row["b"]]
    conditions.unknown_keys = [row["key"] for row in conditions.unknown]
    conditions.explanations = [
        e for e in conditions.explanations
        if e.kind != "condition_unknown" or e.key in conditions.unknown_keys
    ]  # fmt: skip
    notes = [*_claim_notes(a, "a"), *_claim_notes(b, "b")]
    details: dict[str, Any] = {
        "sides": {"a": a.as_json(), "b": b.as_json()},
        "stances": {"a": a.stance.value, "b": b.stance.value},
        "shared_subjects": sorted(
            e.name for e in a.entities if e.entity_id in _subjects(a) & _subjects(b)
        ),
    }
    opposite = {a.stance, b.stance} == {Stance.POSITIVE, Stance.NEGATIVE}
    if not opposite:
        return _finish(
            ConflictType.NO_CONFLICT,
            conditions,
            [_Explanation("same_direction",
                          "The two claims do not point in opposite directions.")],
            details,
        )  # fmt: skip
    setting = _settings_differ(a, b)
    if setting is not None:
        differs = _Explanation(
            "different_setting",
            f"The claims are about different {setting.replace('_', ' ')}s: "
            f"{_describe(a.condition(setting))} and {_describe(b.condition(setting))}.",
            _spans(a.condition(setting), b.condition(setting)),
            setting,
        )
        return _finish(ConflictType.DIFFERENT_SCOPE, conditions, [differs, *notes], details)
    scope = _Explanation(
        "claims_need_reading",
        "Claims state few measured conditions; a person must read both to tell whether they "
        "disagree about the same setting.",
    )
    return _finish(
        ConflictType.INSUFFICIENT_EVIDENCE,
        conditions,
        [scope, *conditions.explanations, *notes],
        details,
    )


def analyse(a: Side, b: Side) -> ConflictAnalysis:
    """The proposed type, the conditions and the alternative explanations for a pair."""
    if isinstance(a, ResultSide) and isinstance(b, ResultSide):
        return analyse_results(a, b)
    if isinstance(a, ClaimSide) and isinstance(b, ClaimSide):
        return analyse_claims(a, b)
    conditions = _compare_conditions(a, b, list(SETTING_KEYS), confirmed=False)
    conditions.unknown = [row for row in conditions.unknown if row["a"] or row["b"]]
    mixed = _Explanation(
        "claim_against_result",
        "A claim and a result cannot be compared by code; read the claim against the "
        "reported number and its conditions.",
    )
    notes: list[_Explanation] = []
    if isinstance(a, ClaimSide):
        notes = _claim_notes(a, "a")
    elif isinstance(b, ClaimSide):
        notes = _claim_notes(b, "b")
    return _finish(
        ConflictType.INSUFFICIENT_EVIDENCE,
        conditions,
        [mixed, *notes],
        {"sides": {"a": a.as_json(), "b": b.as_json()}},
    )


def evidence_of(side: Side) -> tuple[UUID, ...]:
    """The spans that support a side's own statement."""
    return side.evidence_span_ids


def condition_evidence(side: Side, rows: Iterable[Mapping[str, Any]], letter: str) -> set[UUID]:
    """Spans that state the conditions listed in ``rows`` for one side."""
    spans: set[UUID] = set()
    for row in rows:
        value = row.get(letter)
        if value and value.get("evidence_span_id"):
            spans.add(UUID(value["evidence_span_id"]))
    return spans
