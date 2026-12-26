"""The hypothesis workbench of a project (workflow E).

A hypothesis is written by a researcher or drafted from a candidate gap or a conflict
assessment, and is made testable here: a null hypothesis, a prediction, falsification criteria,
an experiment proposal whose baselines carry their comparability (requirement E3), the evidence
for it and a search for evidence against it with a record of what was searched (invariant I8,
requirement E1). Only then can it go to review, and only a person's approving review accepts
it (E4). A drafted hypothesis is ``proposed`` until then.

Editing is allowed while a hypothesis is a draft or proposed; under review and after a
decision it is frozen, as the database also enforces (migration 0007). Changing the statement
or the prediction clears the counter-evidence search, which no longer covers what it says.
"""

import json
import re
import sys
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.analysis.common import (
    MAX_SHORT_TEXT,
    MAX_TEXT,
    STALE,
    check_version,
    optional_text,
    required_text,
    text_list,
)
from app.application.analysis.gaps import observation
from app.application.analysis.sides import ProjectScope, project_scope, result_sides
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.research.counterevidence import (
    SCOPE,
    CounterEvidenceSearch,
    CounterQuery,
    CounterSearch,
)
from app.application.research.locating import store_spans
from app.application.research.service import RESEARCH
from app.application.retrieval.service import Corpus, RetrievalService
from app.domain.analysis.comparability import (
    Comparability,
    ReportedResult,
    StatedCondition,
    compare,
)
from app.domain.analysis.conflicts import ResultSide, analyse
from app.domain.analysis.gaps import GAP_RULES_VERSION, find_gaps, setting_key
from app.domain.analysis.hypotheses import (
    REVIEW_REQUIREMENTS,
    TEMPLATE_DRAFTER,
    HypothesisDraft,
    PlannedCondition,
    can_move,
    draft_from_conflict,
    draft_from_gap,
    missing_for_review,
)
from app.domain.analysis.models import (
    CoverageRecord,
    ExperimentBaseline,
    ExperimentProposal,
    FalsificationCriterion,
    Hypothesis,
    HypothesisEvidence,
)
from app.domain.claims.models import Claim
from app.domain.common.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    InvalidTransitionError,
    InvariantViolationError,
    NotFoundError,
    UnavailableError,
)
from app.domain.common.ids import new_id
from app.domain.extraction.models import Condition, ConditionSet, Entity
from app.domain.extraction.verification import name_key
from app.domain.graph.models import HumanReview
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.models import EvidenceSpan
from app.domain.research.counterevidence import Relation
from app.domain.retrieval.records import RunRecord
from app.domain.vocabulary import (
    ComparabilityLevel,
    ConditionValueSource,
    ConflictSideType,
    EvidenceRole,
    HypothesisOrigin,
    HypothesisStatus,
    MetricDirection,
    ProposalStatus,
    ResearchWorkflow,
    ReviewableType,
    ReviewDecision,
    ValueOrigin,
)

_KEY = re.compile(r"^(custom:)?[a-z][a-z0-9_]*$")
_EDITABLE_FIELDS = frozenset(
    {
        "statement",
        "motivation",
        "null_hypothesis",
        "null_not_applicable_reason",
        "assumptions",
        "predicted_observation",
        "feasibility",
    }
)
# Changing these makes the last counter-evidence search out of date.
_SEARCHED_FIELDS = frozenset({"statement", "predicted_observation"})
_REVIEW_OUTCOME = {
    ReviewDecision.APPROVED: HypothesisStatus.ACCEPTED,
    ReviewDecision.REJECTED: HypothesisStatus.REJECTED,
    ReviewDecision.CHANGES_REQUESTED: HypothesisStatus.PROPOSED,
}
MAX_ITEMS = 20
MAX_JSON = 4_000
MAX_SEED = 2**31 - 1
BUILTIN_JUDGE_NOTE = (
    "The built-in judge marks sentences that share words with the statement and contain a "
    "contrast cue as qualifying; it does not read for meaning."
)


# ----------------------------------------------------------------------------------- inputs
@dataclass(frozen=True, slots=True)
class HypothesisInput:
    statement: str
    motivation: str | None = None
    null_hypothesis: str | None = None
    null_not_applicable_reason: str | None = None
    assumptions: tuple[str, ...] = ()
    predicted_observation: str | None = None
    feasibility: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class BaselineInput:
    entity_id: UUID
    reported_result_id: UUID | None = None
    notes: str | None = None


@dataclass(frozen=True, slots=True)
class ProposalInput:
    design_summary: str
    datasets: tuple[Mapping[str, Any], ...] = ()
    metrics: tuple[Mapping[str, Any], ...] = ()
    controls: tuple[str, ...] = ()
    seeds: tuple[int, ...] = ()
    compute_estimate: Mapping[str, Any] = field(default_factory=dict)
    planned_conditions: tuple[PlannedCondition, ...] = ()
    baselines: tuple[BaselineInput, ...] = ()


# ------------------------------------------------------------------------------------ views
@dataclass(frozen=True, slots=True)
class EvidenceItem:
    link: HypothesisEvidence
    label: str | None
    span: EvidenceSpan | None = None
    paper_title: str | None = None
    version_label: str | None = None


@dataclass(frozen=True, slots=True)
class BaselineView:
    baseline: ExperimentBaseline
    entity_name: str | None
    result_label: str | None
    # Against the planned conditions, as the records stand now.
    comparison: Comparability | None


@dataclass(frozen=True, slots=True)
class ProposalView:
    proposal: ExperimentProposal
    planned_conditions: list[Condition]
    baselines: list[BaselineView]


@dataclass(frozen=True, slots=True)
class HypothesisView:
    hypothesis: Hypothesis
    evidence: list[EvidenceItem]
    criteria: list[FalsificationCriterion]
    proposals: list[ProposalView]
    coverage: CoverageRecord | None
    reviews: list[HumanReview]
    # What review still needs, by key (REVIEW_REQUIREMENTS).
    missing: list[str]


# --------------------------------------------------------------------------------- checking
def _json_object(value: Mapping[str, Any], name: str) -> dict[str, Any]:
    data = dict(value)
    try:
        encoded = json.dumps(data, allow_nan=False)
    except (TypeError, ValueError) as error:
        raise InvalidInputError(f"{name} must be a JSON object") from error
    if len(encoded) > MAX_JSON:
        raise InvalidInputError(f"{name} is larger than {MAX_JSON} characters")
    return data


def _named(items: Sequence[Mapping[str, Any]], name: str, extra: str) -> list[dict[str, Any]]:
    """Datasets or metrics: each a name and one optional detail (version or protocol)."""
    if len(items) > MAX_ITEMS:
        raise InvalidInputError(f"{name} holds more than {MAX_ITEMS} items")
    cleaned: list[dict[str, Any]] = []
    for item in items:
        label = required_text(item.get("name"), f"{name} name", limit=MAX_SHORT_TEXT)
        detail = item.get(extra)
        cleaned.append(
            {
                "name": label,
                extra: optional_text(str(detail), f"{name} {extra}", limit=MAX_SHORT_TEXT)
                if detail is not None
                else None,
            }
        )
    return cleaned


def _seeds(seeds: Sequence[int]) -> list[int]:
    if len(seeds) > 50:
        raise InvalidInputError("seeds holds more than 50 items")
    if any(not isinstance(s, int) or isinstance(s, bool) or not 0 <= s <= MAX_SEED for s in seeds):
        raise InvalidInputError(f"a seed must be an integer from 0 to {MAX_SEED}")
    return list(dict.fromkeys(seeds))


def _planned(conditions: Sequence[PlannedCondition]) -> list[PlannedCondition]:
    if len(conditions) > MAX_ITEMS:
        raise InvalidInputError(f"planned conditions hold more than {MAX_ITEMS} items")
    seen: set[str] = set()
    cleaned: list[PlannedCondition] = []
    for condition in conditions:
        key = condition.key.strip()
        if not _KEY.match(key):
            raise InvalidInputError(
                f"condition key {key!r} must be lower case letters, digits and underscores, "
                "optionally after custom:"
            )
        if key in seen:
            raise InvalidInputError(f"condition {key} is planned twice")
        seen.add(key)
        value = required_text(condition.value_text, f"value of {key}", limit=MAX_SHORT_TEXT)
        unit = optional_text(condition.unit, f"unit of {key}", limit=50)
        cleaned.append(PlannedCondition(key, value, unit))
    return cleaned


def _planned_result(
    side: ResultSide, metrics: Sequence[Mapping[str, Any]], conditions: Sequence[Condition]
) -> ReportedResult:
    """The planned experiment as the comparability rules see a result: the same metric only
    when the proposal names the baseline's metric."""
    names = {name_key(str(m.get("name") or "")) for m in metrics}
    same = name_key(side.metric_name) in names
    return ReportedResult(
        metric_id=side.metric_id if same else new_id(),
        metric_name=side.metric_name if same else next(iter(metrics), {}).get("name"),
        value_origin=ValueOrigin.OWN_MEASUREMENT,
        conditions={
            c.key: StatedCondition(c.value_text, c.unit, ConditionValueSource.PLANNED)
            for c in conditions
        },
        # The plan is the researcher's own; the baseline's review decides confirmation.
        conditions_accepted=True,
    )


def _best_first(side: ResultSide) -> tuple[int, Decimal, str]:
    if side.value_numeric is None:
        return (1, Decimal(0), str(side.result_id))
    value = side.value_numeric
    if side.direction is MetricDirection.HIGHER_IS_BETTER:
        value = -value
    return (0, value, str(side.result_id))


def _baselines(
    result_ids: Sequence[UUID], sides: Mapping[UUID, ResultSide]
) -> tuple[BaselineInput, ...]:
    """Baselines of a drafted proposal: the reported results it compares with, each under the
    method that reported it. A result without a named method cannot be a baseline."""
    baselines: list[BaselineInput] = []
    for result_id in result_ids:
        side = sides.get(result_id)
        if side is not None and side.subject_id is not None:
            baselines.append(
                BaselineInput(side.subject_id, result_id, f"Reported by {side.paper_title}.")
            )
    return tuple(baselines)


@dataclass(frozen=True, slots=True)
class _DraftContext:
    run: RunRecord
    draft: HypothesisDraft
    corpus: Corpus
    paper_ids: tuple[UUID, ...] | None = None


class HypothesisService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        retrieval: RetrievalService,
        counter: CounterEvidenceSearch | None,
        *,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._retrieval = retrieval
        self._counter = counter
        self._clock = clock

    def versions(self) -> dict[str, Any]:
        return {
            "drafter": TEMPLATE_DRAFTER,
            "gap_rules": GAP_RULES_VERSION,
            "counterevidence_judge": self._counter.identity.as_json() if self._counter else None,
        }

    # ------------------------------------------------------------------------- reads
    def get(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, hypothesis_id: UUID
    ) -> HypothesisView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            scope = project_scope(uow, workspace_id, project_id)
            return self._view(uow, workspace_id, scope, self._load(uow, project_id, hypothesis_id))

    def list_hypotheses(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        status: HypothesisStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Hypothesis]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            return uow.analysis.list_hypotheses(
                project_id, status=status, limit=limit, offset=offset
            )

    # ----------------------------------------------------------------------- writing
    def create(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, data: HypothesisInput
    ) -> HypothesisView:
        """A researcher's hypothesis, as a draft."""
        fields = self._fields(
            {
                "statement": data.statement,
                "motivation": data.motivation,
                "null_hypothesis": data.null_hypothesis,
                "null_not_applicable_reason": data.null_not_applicable_reason,
                "assumptions": data.assumptions,
                "predicted_observation": data.predicted_observation,
                "feasibility": data.feasibility,
            }
        )
        if not fields.get("statement"):
            raise InvalidInputError("statement must not be empty")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = Hypothesis(
                id=new_id(),
                tenant_id=principal.tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                origin=HypothesisOrigin.HUMAN,
                generating_run_id=None,
                statement=fields["statement"],
                motivation=fields.get("motivation"),
                null_hypothesis=fields.get("null_hypothesis"),
                null_not_applicable_reason=fields.get("null_not_applicable_reason"),
                assumptions=tuple(fields.get("assumptions", ())),
                predicted_observation=fields.get("predicted_observation"),
                coverage_record_id=None,
                counterevidence_searched_at=None,
                feasibility=fields.get("feasibility", {}),
                basis={},
                status=HypothesisStatus.DRAFT,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.analysis.add_hypothesis(hypothesis)
            self._audit(uow, principal, "hypothesis.created", hypothesis)
            return self._view(uow, workspace_id, scope, hypothesis)

    def update(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        changes: Mapping[str, Any],
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        unknown = set(changes) - _EDITABLE_FIELDS
        if unknown:
            raise InvalidInputError(f"these fields cannot be changed: {', '.join(sorted(unknown))}")
        fields = self._fields(changes)
        if "statement" in changes and not fields.get("statement"):
            raise InvalidInputError("statement must not be empty")

        def change(h: Hypothesis) -> Hypothesis:
            values: dict[str, Any] = {
                key: tuple(value) if key == "assumptions" else value
                for key, value in fields.items()
            }
            updated = replace(h, **values)
            if any(getattr(updated, k) != getattr(h, k) for k in _SEARCHED_FIELDS):
                updated = replace(
                    updated, coverage_record_id=None, counterevidence_searched_at=None
                )
            return updated

        return self._edit(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            "hypothesis.updated",
            change,
        )

    def add_evidence(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        role: EvidenceRole,
        evidence_span_id: UUID | None = None,
        claim_id: UUID | None = None,
        result_id: UUID | None = None,
        note: str | None = None,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """Link a span, a claim or a result as evidence for, against or around it."""
        targets = [t for t in (evidence_span_id, claim_id, result_id) if t is not None]
        if len(targets) != 1:
            raise InvalidInputError("give exactly one of evidence_span_id, claim_id, result_id")
        text = optional_text(note, "note", limit=MAX_TEXT)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._touch(uow, project_id, hypothesis_id, expected_version)
            if (
                evidence_span_id is not None
                and uow.library.get_span(workspace_id, evidence_span_id) is None
            ):
                raise NotFoundError("evidence span", evidence_span_id)
            if claim_id is not None:
                claim = uow.claims.get_claim(workspace_id, claim_id)
                if claim is None or claim.project_id not in (None, project_id):
                    raise NotFoundError("claim", claim_id)
            if result_id is not None and not uow.extraction.get_results(workspace_id, [result_id]):
                raise NotFoundError("result", result_id)
            existing = uow.analysis.list_hypothesis_evidence(hypothesis.id)
            duplicate = any(
                link.evidence_role is role
                and (link.evidence_span_id, link.claim_id, link.result_id)
                == (evidence_span_id, claim_id, result_id)
                for link in existing
            )
            if not duplicate:
                uow.analysis.add_hypothesis_evidence(
                    [
                        self._evidence(
                            principal,
                            hypothesis,
                            role,
                            note=text,
                            evidence_span_id=evidence_span_id,
                            claim_id=claim_id,
                            result_id=result_id,
                        )
                    ]
                )
                self._audit(uow, principal, "hypothesis.evidence_added", hypothesis)
            return self._view(uow, workspace_id, scope, hypothesis)

    def remove_evidence(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        link_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        return self._remove(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            "hypothesis.evidence_removed",
            "evidence link",
            link_id,
            lambda uow: uow.analysis.delete_hypothesis_evidence(hypothesis_id, link_id),
        )

    def add_criterion(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        observable_outcome: str,
        decision_rule: str,
        experiment_proposal_id: UUID | None = None,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """A falsification criterion: what would be observed, and when it rejects."""
        outcome = required_text(observable_outcome, "observable_outcome")
        rule = required_text(decision_rule, "decision_rule")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._touch(uow, project_id, hypothesis_id, expected_version)
            if experiment_proposal_id is not None and experiment_proposal_id not in {
                p.id for p in uow.analysis.list_proposals(hypothesis.id)
            }:
                raise NotFoundError(
                    "experiment proposal of this hypothesis", experiment_proposal_id
                )
            uow.analysis.add_criterion(
                self._criterion(principal, hypothesis, outcome, rule, experiment_proposal_id)
            )
            self._audit(uow, principal, "hypothesis.criterion_added", hypothesis)
            return self._view(uow, workspace_id, scope, hypothesis)

    def remove_criterion(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        criterion_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        return self._remove(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            "hypothesis.criterion_removed",
            "falsification criterion",
            criterion_id,
            lambda uow: uow.analysis.delete_criterion(hypothesis_id, criterion_id),
        )

    def add_proposal(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        data: ProposalInput,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """An experiment proposal with its planned conditions and baselines (E3)."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._touch(uow, project_id, hypothesis_id, expected_version)
            self._add_proposal(uow, principal, scope, hypothesis, data)
            self._audit(uow, principal, "hypothesis.proposal_added", hypothesis)
            return self._view(uow, workspace_id, scope, hypothesis)

    def remove_proposal(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        proposal_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        return self._remove(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            "hypothesis.proposal_removed",
            "experiment proposal",
            proposal_id,
            lambda uow: uow.analysis.delete_proposal(hypothesis_id, proposal_id),
        )

    def search_counterevidence(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """Search the project's papers for evidence against the statement and the prediction,
        record what was searched, and link what was found (invariant I8, rule C7)."""
        counter = self._require_counter()
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            project_scope(uow, workspace_id, project_id)
            hypothesis = self._editable(uow, project_id, hypothesis_id)
            check_version(hypothesis.row_version, expected_version)
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            support = [
                link.evidence_span_id
                for link in uow.analysis.list_hypothesis_evidence(hypothesis.id)
                if link.evidence_role is EvidenceRole.SUPPORT and link.evidence_span_id
            ]
            exclude = frozenset(
                uow.retrieval.chunks_for_spans(
                    support, self._retrieval.settings.chunker_version
                ).values()
            )
        try:
            search = counter.search(
                principal, workspace_id, corpus, self._queries(hypothesis, exclude)
            )
        except DomainError as error:
            raise UnavailableError(f"the counter-evidence search failed: {error.detail}") from error

        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            current = self._editable(uow, project_id, hypothesis_id)
            if current.row_version != hypothesis.row_version:
                raise ConflictError(STALE)
            now = self._clock()
            record, _ = self._record_search(uow, principal, current, corpus, search, now)
            updated = uow.analysis.update_hypothesis(
                replace(current, coverage_record_id=record.id, counterevidence_searched_at=now)
            )
            if updated is None:
                raise ConflictError(STALE)
            self._audit(
                uow,
                principal,
                "hypothesis.counterevidence_searched",
                updated,
                extra={"found": search.found, "coverage_record_id": str(record.id)},
            )
            return self._view(uow, workspace_id, scope, updated)

    # --------------------------------------------------------------------- lifecycle
    def propose(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """A draft becomes a proposal; it needs a null hypothesis or the reason none applies."""

        def check(uow: UnitOfWork, h: Hypothesis) -> None:
            if not (h.null_hypothesis or h.null_not_applicable_reason):
                raise InvalidInputError(
                    f"a proposal needs {REVIEW_REQUIREMENTS['null_hypothesis']}"
                )

        return self._move(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            HypothesisStatus.PROPOSED,
            Permission.WRITE_CLAIMS,
            "hypothesis.proposed",
            allowed=(HypothesisStatus.DRAFT,),
            check=check,
        )

    def submit(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """A proposal goes to review once it meets every requirement of review (E1)."""

        def check(uow: UnitOfWork, h: Hypothesis) -> None:
            missing = missing_for_review(h, len(uow.analysis.list_criteria(h.id)))
            if missing:
                raise InvalidInputError(
                    "before review the hypothesis needs "
                    + "; ".join(REVIEW_REQUIREMENTS[key] for key in missing)
                )

        return self._move(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            HypothesisStatus.UNDER_REVIEW,
            Permission.WRITE_CLAIMS,
            "hypothesis.submitted",
            allowed=(HypothesisStatus.PROPOSED,),
            check=check,
        )

    def review(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        decision: ReviewDecision,
        rationale: str | None = None,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """A reviewer approves (accepted), rejects, or asks for changes (back to proposed)."""
        reason = optional_text(rationale, "rationale", limit=MAX_TEXT)
        if decision is not ReviewDecision.APPROVED and reason is None:
            raise InvalidInputError("a rejection or a request for changes needs a rationale")
        target = _REVIEW_OUTCOME[decision]

        def check(uow: UnitOfWork, h: Hypothesis) -> None:
            if target is HypothesisStatus.ACCEPTED:
                missing = missing_for_review(h, len(uow.analysis.list_criteria(h.id)))
                if missing:
                    raise InvariantViolationError(
                        "the hypothesis cannot be accepted without "
                        + "; ".join(REVIEW_REQUIREMENTS[key] for key in missing)
                    )
            uow.analysis.add_review(
                HumanReview(
                    id=new_id(),
                    tenant_id=h.tenant_id,
                    workspace_id=h.workspace_id,
                    project_id=h.project_id,
                    object_type=ReviewableType.HYPOTHESIS,
                    object_id=h.id,
                    reviewer_id=principal.user_id,
                    decision=decision,
                    rationale=reason,
                    created_at=self._clock(),
                    created_by=principal.user_id,
                )
            )

        return self._move(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            target,
            Permission.REVIEW,
            "hypothesis.reviewed",
            allowed=(HypothesisStatus.UNDER_REVIEW,),
            check=check,
            extra={"decision": decision.value, "rationale": reason},
        )

    def archive(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> HypothesisView:
        """Set a hypothesis aside; it is kept, never deleted."""
        return self._move(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version,
            HypothesisStatus.ARCHIVED,
            Permission.MANAGE_PROJECTS,
            "hypothesis.archived",
            allowed=tuple(s for s in HypothesisStatus if can_move(s, HypothesisStatus.ARCHIVED)),
        )

    # ------------------------------------------------------------------------ drafts
    def draft_from_gap(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        gap_run_id: UUID,
        candidate_index: int,
    ) -> HypothesisView:
        """Draft a transfer hypothesis from a candidate gap of a gap analysis."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            run = uow.retrieval.get_run(
                RESEARCH, project_id, gap_run_id, workflow=ResearchWorkflow.GAP_ANALYSIS
            )
            if run is None or not run.outputs:
                raise NotFoundError("gap analysis", gap_run_id)
            stored = next(
                (c for c in run.outputs.get("candidates", []) if c.get("index") == candidate_index),
                None,
            )
            if stored is None:
                raise NotFoundError("candidate gap", str(candidate_index))
            subject_id, metric_id = UUID(stored["subject_id"]), UUID(stored["metric_id"])
            setting = setting_key(stored["setting"])
            sides = result_sides(uow, workspace_id, scope)
            coverage = find_gaps(
                [o for o in map(observation, sides) if o is not None],
                metric_id=metric_id,
                limit=sys.maxsize,
            )
            gap = next(
                (
                    g
                    for g in coverage.candidates
                    if (g.subject_id, g.setting, g.metric_id) == (subject_id, setting, metric_id)
                ),
                None,
            )
            if gap is None:
                raise InvalidInputError(
                    "this cell is no longer a candidate gap (a result now fills it or the "
                    "results changed); run the gap analysis again"
                )
            by_id = {s.result_id: s for s in sides}
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            draft = draft_from_gap(
                gap,
                best=by_id.get(gap.best.result_id) if gap.best else None,
                own=[by_id[r] for r in gap.subject_results if r in by_id],
                baselines=sorted(
                    (by_id[r] for r in gap.setting_results if r in by_id), key=_best_first
                ),
                papers_searched=len({paper for paper, _, _ in corpus.indexed}),
            )
            draft = replace(draft, basis={**draft.basis, "gap_run_id": str(gap_run_id)})
            context = self._start_draft(
                uow,
                principal,
                workspace_id,
                project_id,
                draft,
                corpus,
                inputs={"gap_run_id": str(gap_run_id), "candidate_index": candidate_index},
            )
        return self._finish_draft(principal, workspace_id, project_id, context)

    def draft_from_conflict(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, *, assessment_id: UUID
    ) -> HypothesisView:
        """Draft a hypothesis that one condition explains a conflict between two results."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            assessment = uow.analysis.get_conflict(project_id, assessment_id)
            if assessment is None:
                raise NotFoundError("conflict assessment", assessment_id)
            refs = (assessment.side_a, assessment.side_b)
            if any(ref.side_type is not ConflictSideType.RESULT for ref in refs):
                raise InvalidInputError(
                    "only a conflict between two results can be drafted from; write a "
                    "hypothesis about claims by hand"
                )
            sides = {
                s.result_id: s
                for s in result_sides(uow, workspace_id, scope, [r.side_id for r in refs])
            }
            if any(ref.side_id not in sides for ref in refs):
                raise InvalidInputError(
                    "a side of this assessment is no longer a current result of the project"
                )
            a, b = sides[assessment.side_a.side_id], sides[assessment.side_b.side_id]
            draft = draft_from_conflict(a, b, analyse(a, b), assessment_id=assessment.id)
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            context = self._start_draft(
                uow,
                principal,
                workspace_id,
                project_id,
                draft,
                corpus,
                inputs={"conflict_assessment_id": str(assessment_id)},
            )
        return self._finish_draft(principal, workspace_id, project_id, context)

    # ----------------------------------------------------------------------- helpers
    def _start_draft(
        self,
        uow: UnitOfWork,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        draft: HypothesisDraft,
        corpus: Corpus,
        *,
        inputs: Mapping[str, Any],
    ) -> _DraftContext:
        run = RunRecord.start(
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            configuration={"drafter": TEMPLATE_DRAFTER, "source": draft.basis.get("kind")},
            inputs=dict(inputs),
            versions=self.versions(),
            now=self._clock(),
            created_by=principal.user_id,
            workflow=ResearchWorkflow.HYPOTHESIS_DRAFT,
        )
        uow.retrieval.add_run(RESEARCH, run)
        return _DraftContext(run, draft, corpus)

    def _finish_draft(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, context: _DraftContext
    ) -> HypothesisView:
        """Search for counter-evidence, then write the hypothesis with its parts. A failed
        search leaves the hypothesis without one, to be repeated; the draft is kept."""
        run, draft, corpus = context.run, context.draft, context.corpus
        search: CounterSearch | None = None
        failure: str | None = None
        if self._counter is None:
            failure = "counter-evidence search is turned off"
        else:
            try:
                search = self._counter.search(
                    principal,
                    workspace_id,
                    corpus,
                    [
                        CounterQuery("statement", draft.statement),
                        CounterQuery("prediction", draft.predicted_observation),
                    ],
                )
            except DomainError as error:
                failure = error.detail
        try:
            with self._uow.begin(principal.tenant_id) as uow:
                open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
                scope = project_scope(uow, workspace_id, project_id)
                now = self._clock()
                hypothesis = Hypothesis(
                    id=new_id(),
                    tenant_id=principal.tenant_id,
                    workspace_id=workspace_id,
                    project_id=project_id,
                    origin=HypothesisOrigin.SYSTEM_GENERATED,
                    generating_run_id=run.id,
                    statement=draft.statement,
                    motivation=draft.motivation,
                    null_hypothesis=draft.null_hypothesis,
                    null_not_applicable_reason=None,
                    assumptions=draft.assumptions,
                    predicted_observation=draft.predicted_observation,
                    coverage_record_id=None,
                    counterevidence_searched_at=None,
                    feasibility={},
                    basis=draft.basis,
                    # Requirement E4: a drafted hypothesis waits for a person.
                    status=HypothesisStatus.PROPOSED,
                    created_at=now,
                    created_by=principal.user_id,
                )
                uow.analysis.add_hypothesis(hypothesis)
                experiment = draft.experiment
                sides = {
                    s.result_id: s
                    for s in result_sides(uow, workspace_id, scope, experiment.baseline_results)
                }
                proposal = self._add_proposal(
                    uow,
                    principal,
                    scope,
                    hypothesis,
                    ProposalInput(
                        design_summary=experiment.design_summary,
                        datasets=experiment.datasets,
                        metrics=experiment.metrics,
                        controls=experiment.controls,
                        seeds=experiment.seeds,
                        planned_conditions=experiment.planned_conditions,
                        baselines=_baselines(experiment.baseline_results, sides),
                    ),
                )
                for outcome, rule in draft.criteria:
                    uow.analysis.add_criterion(
                        self._criterion(principal, hypothesis, outcome, rule, proposal.id)
                    )
                uow.analysis.add_hypothesis_evidence(
                    [
                        self._evidence(
                            principal,
                            hypothesis,
                            item.role,
                            note=item.note,
                            result_id=item.result_id,
                        )
                        for item in draft.evidence
                    ]
                )
                counter_json: dict[str, Any]
                if search is not None:
                    record, _ = self._record_search(uow, principal, hypothesis, corpus, search, now)
                    stored = uow.analysis.update_hypothesis(
                        replace(
                            hypothesis,
                            coverage_record_id=record.id,
                            counterevidence_searched_at=now,
                        )
                    )
                    if stored is None:
                        raise ConflictError(STALE)
                    hypothesis = stored
                    counter_json = {"status": "completed", "found": search.found,
                                    "summary": search.summary(),
                                    "coverage_record_id": str(record.id)}  # fmt: skip
                else:
                    counter_json = {"status": "not_run", "reason": failure}
                finished = run.succeeded(
                    {
                        "hypothesis_id": str(hypothesis.id),
                        "drafter": TEMPLATE_DRAFTER,
                        "basis": draft.basis,
                        "counterevidence": counter_json,
                    },
                    self._clock(),
                )
                uow.retrieval.finish_run(RESEARCH, finished)
                self._audit(
                    uow,
                    principal,
                    "hypothesis.drafted",
                    hypothesis,
                    extra={"run_id": str(run.id), "basis": draft.basis.get("kind")},
                )
                return self._view(uow, workspace_id, scope, hypothesis)
        except Exception:
            failed = run.failed(
                {"failure_class": "internal_error", "message": "the draft could not be stored"},
                self._clock(),
            )
            with self._uow.begin(principal.tenant_id) as uow:
                uow.retrieval.finish_run(RESEARCH, failed)
            raise

    def _queries(self, hypothesis: Hypothesis, exclude: frozenset[UUID]) -> list[CounterQuery]:
        queries = [CounterQuery("statement", hypothesis.statement, exclude)]
        prediction = hypothesis.predicted_observation
        if prediction and prediction.strip() != hypothesis.statement.strip():
            queries.append(CounterQuery("prediction", prediction, exclude))
        return queries

    def _record_search(
        self,
        uow: UnitOfWork,
        principal: Principal,
        hypothesis: Hypothesis,
        corpus: Corpus,
        search: CounterSearch,
        now: datetime,
    ) -> tuple[CoverageRecord, list[HypothesisEvidence]]:
        """The coverage record of a counter-evidence search and the evidence it found."""
        span_ids = store_spans(uow, search.spans())
        judge = search.judge
        judged = (
            BUILTIN_JUDGE_NOTE
            if judge.provider == "builtin"
            else f"Passages were judged by {judge.model}; every quote was located in its paper."
        )
        record = CoverageRecord(
            id=new_id(),
            tenant_id=hypothesis.tenant_id,
            workspace_id=hypothesis.workspace_id,
            project_id=hypothesis.project_id,
            corpus_snapshot_id=corpus.snapshot_id,
            queries=tuple(outcome.query.text for outcome in search.outcomes),
            retrieval_modes=(self._retrieval.settings.default_mode.value,),
            external_sources=(),
            papers_considered=search.papers_searched,
            limitations=f"{SCOPE} {search.summary()} {judged}",
            created_at=now,
            created_by=principal.user_id,
        )
        uow.analysis.add_coverage(record)
        known = {
            link.evidence_span_id
            for link in uow.analysis.list_hypothesis_evidence(hypothesis.id)
            if link.evidence_span_id
        }
        links: list[HypothesisEvidence] = []
        for outcome in search.outcomes:
            for finding in outcome.findings:
                span_id = span_ids.get(finding.located.span.id, finding.located.span.id)
                if span_id in known:
                    continue
                known.add(span_id)
                links.append(
                    self._evidence(
                        principal,
                        hypothesis,
                        EvidenceRole.REFUTE
                        if finding.relation is Relation.CONTRADICTS
                        else EvidenceRole.CONTEXT,
                        note=f"Counter-evidence ({finding.relation.value}): {finding.reason}",
                        evidence_span_id=span_id,
                    )
                )
        uow.analysis.add_hypothesis_evidence(links)
        return record, links

    def _add_proposal(
        self,
        uow: UnitOfWork,
        principal: Principal,
        scope: ProjectScope,
        hypothesis: Hypothesis,
        data: ProposalInput,
    ) -> ExperimentProposal:
        summary = required_text(data.design_summary, "design_summary")
        datasets = _named(data.datasets, "dataset", "version")
        metrics = _named(data.metrics, "metric", "protocol")
        controls = text_list(list(data.controls), "controls", limit=MAX_ITEMS)
        seeds = _seeds(data.seeds)
        estimate = _json_object(data.compute_estimate, "compute_estimate")
        planned = _planned(data.planned_conditions)
        if len(data.baselines) > MAX_ITEMS:
            raise InvalidInputError(f"baselines hold more than {MAX_ITEMS} items")
        now = self._clock()
        condition_set: ConditionSet | None = None
        conditions: list[Condition] = []
        if planned:
            condition_set = ConditionSet(
                id=new_id(),
                tenant_id=hypothesis.tenant_id,
                workspace_id=hypothesis.workspace_id,
                project_id=hypothesis.project_id,
                label=f"Planned conditions: {summary[:120]}",
                created_at=now,
                created_by=principal.user_id,
            )
            conditions = [
                Condition(
                    id=new_id(),
                    tenant_id=hypothesis.tenant_id,
                    workspace_id=hypothesis.workspace_id,
                    condition_set_id=condition_set.id,
                    key=c.key,
                    value_text=c.value_text,
                    unit=c.unit,
                    value_source=ConditionValueSource.PLANNED,
                    evidence_span_id=None,
                    inference_basis=None,
                    created_at=now,
                    created_by=principal.user_id,
                )
                for c in planned
            ]
            uow.extraction.add_condition_set(condition_set, conditions)
        proposal = ExperimentProposal(
            id=new_id(),
            tenant_id=hypothesis.tenant_id,
            workspace_id=hypothesis.workspace_id,
            project_id=hypothesis.project_id,
            hypothesis_id=hypothesis.id,
            design_summary=summary,
            condition_set_id=condition_set.id if condition_set else None,
            datasets=tuple(datasets),
            metrics=tuple(metrics),
            controls=tuple(controls),
            seeds=tuple(seeds),
            compute_estimate=estimate,
            status=ProposalStatus.DRAFT,
            created_at=now,
            created_by=principal.user_id,
        )
        uow.analysis.add_proposal(proposal)

        # Entities are looked up in the whole tenant; one of another workspace is not found.
        entities = {
            entity.id
            for entity in uow.extraction.get_entities(
                {b.entity_id for b in data.baselines}
            ).values()
            if entity.workspace_id == hypothesis.workspace_id
        }
        results = {
            s.result_id: s
            for s in result_sides(
                uow,
                hypothesis.workspace_id,
                scope,
                {b.reported_result_id for b in data.baselines if b.reported_result_id},
            )
        }
        baselines: list[ExperimentBaseline] = []
        for item in data.baselines:
            if item.entity_id not in entities:
                raise NotFoundError("entity", item.entity_id)
            level: ComparabilityLevel | None = None
            if item.reported_result_id is not None:
                side = results.get(item.reported_result_id)
                if side is None:
                    raise NotFoundError("result in this project", item.reported_result_id)
                level = compare(_planned_result(side, metrics, conditions), side.reported).level
            baselines.append(
                ExperimentBaseline(
                    id=new_id(),
                    tenant_id=hypothesis.tenant_id,
                    workspace_id=hypothesis.workspace_id,
                    project_id=hypothesis.project_id,
                    experiment_proposal_id=proposal.id,
                    baseline_entity_id=item.entity_id,
                    reported_result_id=item.reported_result_id,
                    comparability=level,
                    notes=optional_text(item.notes, "baseline notes", limit=MAX_TEXT),
                    created_at=now,
                    created_by=principal.user_id,
                )
            )
        uow.analysis.add_baselines(baselines)
        return proposal

    def _fields(self, values: Mapping[str, Any]) -> dict[str, Any]:
        cleaned: dict[str, Any] = {}
        for key, value in values.items():
            if key == "assumptions":
                cleaned[key] = text_list(list(value or ()), "assumptions", limit=MAX_ITEMS)
            elif key == "feasibility":
                cleaned[key] = _json_object(value or {}, "feasibility")
            elif key in _EDITABLE_FIELDS:
                cleaned[key] = optional_text(value, key, limit=MAX_TEXT)
        return cleaned

    def _criterion(
        self,
        principal: Principal,
        hypothesis: Hypothesis,
        outcome: str,
        rule: str,
        proposal_id: UUID | None,
    ) -> FalsificationCriterion:
        return FalsificationCriterion(
            id=new_id(),
            tenant_id=hypothesis.tenant_id,
            workspace_id=hypothesis.workspace_id,
            project_id=hypothesis.project_id,
            hypothesis_id=hypothesis.id,
            observable_outcome=outcome,
            decision_rule=rule,
            experiment_proposal_id=proposal_id,
            created_at=self._clock(),
            created_by=principal.user_id,
        )

    def _evidence(
        self,
        principal: Principal,
        hypothesis: Hypothesis,
        role: EvidenceRole,
        *,
        note: str | None,
        evidence_span_id: UUID | None = None,
        claim_id: UUID | None = None,
        result_id: UUID | None = None,
    ) -> HypothesisEvidence:
        return HypothesisEvidence(
            id=new_id(),
            tenant_id=hypothesis.tenant_id,
            workspace_id=hypothesis.workspace_id,
            project_id=hypothesis.project_id,
            hypothesis_id=hypothesis.id,
            evidence_role=role,
            evidence_span_id=evidence_span_id,
            claim_id=claim_id,
            result_id=result_id,
            note=note,
            created_at=self._clock(),
            created_by=principal.user_id,
        )

    def _require_counter(self) -> CounterEvidenceSearch:
        if self._counter is None:
            raise UnavailableError(
                "counter-evidence search is turned off (RESEARCH_COUNTEREVIDENCE=none)"
            )
        return self._counter

    def _edit(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        expected_version: int | None,
        action: str,
        change: Callable[[Hypothesis], Hypothesis],
    ) -> HypothesisView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._editable(uow, project_id, hypothesis_id)
            check_version(hypothesis.row_version, expected_version)
            changed = change(hypothesis)
            if changed == hypothesis:
                return self._view(uow, workspace_id, scope, hypothesis)
            updated = uow.analysis.update_hypothesis(changed)
            if updated is None:
                raise ConflictError(STALE)
            self._audit(uow, principal, action, updated)
            return self._view(uow, workspace_id, scope, updated)

    def _remove(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        expected_version: int | None,
        action: str,
        kind: str,
        item_id: UUID,
        delete: Callable[[UnitOfWork], bool],
    ) -> HypothesisView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._touch(uow, project_id, hypothesis_id, expected_version)
            if not delete(uow):
                raise NotFoundError(kind, item_id)
            self._audit(uow, principal, action, hypothesis, extra={"item_id": str(item_id)})
            return self._view(uow, workspace_id, scope, hypothesis)

    def _move(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        hypothesis_id: UUID,
        expected_version: int | None,
        target: HypothesisStatus,
        permission: Permission,
        action: str,
        *,
        allowed: Sequence[HypothesisStatus],
        check: Callable[[UnitOfWork, Hypothesis], None] | None = None,
        extra: Mapping[str, Any] | None = None,
    ) -> HypothesisView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, permission)
            scope = project_scope(uow, workspace_id, project_id)
            hypothesis = self._load(uow, project_id, hypothesis_id)
            check_version(hypothesis.row_version, expected_version)
            current = hypothesis.status
            if current not in allowed or not can_move(current, target):
                raise InvalidTransitionError(
                    f"a hypothesis that is {current.value} cannot become {target.value}"
                )
            if check is not None:
                check(uow, hypothesis)
            updated = uow.analysis.update_hypothesis(replace(hypothesis, status=target))
            if updated is None:
                raise ConflictError(STALE)
            self._audit(
                uow,
                principal,
                action,
                updated,
                extra={"from": current.value, **(extra or {})},
            )
            return self._view(uow, workspace_id, scope, updated)

    @staticmethod
    def _load(uow: UnitOfWork, project_id: UUID, hypothesis_id: UUID) -> Hypothesis:
        hypothesis = uow.analysis.get_hypothesis(project_id, hypothesis_id)
        if hypothesis is None:
            raise NotFoundError("hypothesis", hypothesis_id)
        return hypothesis

    def _touch(
        self,
        uow: UnitOfWork,
        project_id: UUID,
        hypothesis_id: UUID,
        expected_version: int | None,
    ) -> Hypothesis:
        """The editable hypothesis whose evidence, criteria or proposals are about to change,
        with its version moved on first.

        Changing a part changes the hypothesis: a page that read it before sees a new version,
        and a concurrent submit or review that checked the old parts fails instead of passing
        on what is no longer there. The row stays locked until the change commits.
        """
        hypothesis = self._editable(uow, project_id, hypothesis_id)
        check_version(hypothesis.row_version, expected_version)
        touched = uow.analysis.update_hypothesis(hypothesis)
        if touched is None:
            raise ConflictError(STALE)
        return touched

    def _editable(self, uow: UnitOfWork, project_id: UUID, hypothesis_id: UUID) -> Hypothesis:
        hypothesis = self._load(uow, project_id, hypothesis_id)
        if not hypothesis.status.is_editable:
            raise InvalidTransitionError(
                f"a hypothesis that is {hypothesis.status.value} cannot be changed"
            )
        return hypothesis

    @staticmethod
    def _audit(
        uow: UnitOfWork,
        principal: Principal,
        action: str,
        hypothesis: Hypothesis,
        *,
        extra: Mapping[str, Any] | None = None,
    ) -> None:
        uow.activity.record(
            actor=principal,
            action=action,
            object_type="hypothesis",
            object_id=hypothesis.id,
            workspace_id=hypothesis.workspace_id,
            project_id=hypothesis.project_id,
            after={"status": hypothesis.status.value, **(extra or {})},
        )

    # -------------------------------------------------------------------------- view
    @staticmethod
    def _view(
        uow: UnitOfWork, workspace_id: UUID, scope: ProjectScope, hypothesis: Hypothesis
    ) -> HypothesisView:
        links = uow.analysis.list_hypothesis_evidence(hypothesis.id)
        criteria = uow.analysis.list_criteria(hypothesis.id)
        proposals = uow.analysis.list_proposals(hypothesis.id)
        baselines = uow.analysis.list_baselines([p.id for p in proposals])
        conditions: dict[UUID, list[Condition]] = {}
        for condition in uow.extraction.list_conditions(
            {p.condition_set_id for p in proposals if p.condition_set_id}
        ):
            conditions.setdefault(condition.condition_set_id, []).append(condition)

        spans = uow.library.get_spans(
            workspace_id, {link.evidence_span_id for link in links if link.evidence_span_id}
        )
        labels = uow.retrieval.version_labels({s.paper_version_id for s in spans.values()})
        titles = uow.library.paper_titles(workspace_id, {p for p, _ in labels.values()})
        result_ids = {link.result_id for link in links if link.result_id} | {
            b.reported_result_id for b in baselines if b.reported_result_id
        }
        sides = {s.result_id: s for s in result_sides(uow, workspace_id, scope, result_ids)}
        missing_results = result_ids - set(sides)
        raw_results = (
            {r.id: r for r in uow.extraction.get_results(workspace_id, missing_results)}
            if missing_results
            else {}
        )
        entities: dict[UUID, Entity] = uow.extraction.get_entities(
            {b.baseline_entity_id for b in baselines}
            | {r.metric_entity_id for r in raw_results.values()}
        )
        claims: dict[UUID, Claim | None] = {
            link.claim_id: uow.claims.get_claim(workspace_id, link.claim_id)
            for link in links
            if link.claim_id
        }

        def result_label(result_id: UUID) -> str | None:
            if result_id in sides:
                side = sides[result_id]
                return f"{side.label} ({side.paper_title})"
            raw = raw_results.get(result_id)
            if raw is None:
                return None
            metric = entities.get(raw.metric_entity_id)
            unit = f" {raw.unit}" if raw.unit else ""
            name = metric.canonical_name if metric else "Unnamed metric"
            return f"{name} {raw.value_text}{unit} (not a current result of this project)"

        evidence: list[EvidenceItem] = []
        for link in links:
            span = spans.get(link.evidence_span_id) if link.evidence_span_id else None
            label = labels.get(span.paper_version_id) if span else None
            if span is not None:
                text: str | None = span.exact_text
            elif link.claim_id:
                claim = claims.get(link.claim_id)
                text = claim.proposition if claim else None
            else:
                text = result_label(link.result_id) if link.result_id else None
            evidence.append(
                EvidenceItem(
                    link,
                    text,
                    span,
                    paper_title=titles.get(label[0]) if label else None,
                    version_label=label[1] if label else None,
                )
            )

        views: list[ProposalView] = []
        for proposal in proposals:
            planned = (
                conditions.get(proposal.condition_set_id, []) if proposal.condition_set_id else []
            )
            items: list[BaselineView] = []
            for baseline in baselines:
                if baseline.experiment_proposal_id != proposal.id:
                    continue
                side = (
                    sides.get(baseline.reported_result_id) if baseline.reported_result_id else None
                )
                entity = entities.get(baseline.baseline_entity_id)
                items.append(
                    BaselineView(
                        baseline,
                        entity.canonical_name if entity else None,
                        result_label(baseline.reported_result_id)
                        if baseline.reported_result_id
                        else None,
                        compare(_planned_result(side, proposal.metrics, planned), side.reported)
                        if side
                        else None,
                    )
                )
            views.append(ProposalView(proposal, planned, items))

        coverage = (
            uow.analysis.get_coverage(hypothesis.project_id, hypothesis.coverage_record_id)
            if hypothesis.coverage_record_id
            else None
        )
        return HypothesisView(
            hypothesis=hypothesis,
            evidence=evidence,
            criteria=criteria,
            proposals=views,
            coverage=coverage,
            reviews=uow.analysis.list_reviews(ReviewableType.HYPOTHESIS, hypothesis.id),
            missing=missing_for_review(hypothesis, len(criteria)),
        )
