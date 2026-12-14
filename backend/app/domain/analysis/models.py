"""Records of research analysis owned by a project (ontology §3.8, decision OQ-2).

A conflict assessment compares two claims or results, never two papers (invariant I9). A
hypothesis carries what makes it testable: a null hypothesis, a prediction, falsification
criteria, an experiment proposal, the evidence for and against it, and a coverage record of
what was searched (invariant I8). What a person concludes is recorded as a human review.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.common.ids import new_id
from app.domain.vocabulary import (
    ComparabilityLevel,
    ConflictOrigin,
    ConflictSideType,
    ConflictStatus,
    ConflictType,
    EvidenceRole,
    HypothesisOrigin,
    HypothesisStatus,
    ProposalStatus,
)


@dataclass(frozen=True, slots=True)
class SideRef:
    """One side of a conflict assessment: a claim or a result."""

    side_type: ConflictSideType
    side_id: UUID

    @property
    def key(self) -> str:
        return f"{self.side_type.value}:{self.side_id}"


def pair_key(first: SideRef, second: SideRef) -> str:
    """The two sides in byte order, as the database computes it (``pair_key_matches_sides``)."""
    low, high = sorted((first.key, second.key))
    return f"{low}|{high}"


@dataclass(frozen=True, slots=True)
class ConflictAssessment:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    side_a: SideRef
    side_b: SideRef
    origin: ConflictOrigin
    proposed_type: ConflictType | None
    conflict_type: ConflictType | None
    matching_conditions: Sequence[Mapping[str, Any]]
    differing_conditions: Sequence[Mapping[str, Any]]
    unknown_conditions: Sequence[Mapping[str, Any]]
    alternative_explanations: Sequence[Mapping[str, Any]]
    analysis: Mapping[str, Any]
    status: ConflictStatus
    decision: str | None
    decision_rationale: str | None
    decided_by: UUID | None
    decided_at: datetime | None
    supersedes_id: UUID | None
    is_current: bool
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime | None = None
    row_version: int = 1

    @property
    def pair_key(self) -> str:
        return pair_key(self.side_a, self.side_b)

    @classmethod
    def open(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        project_id: UUID,
        side_a: SideRef,
        side_b: SideRef,
        origin: ConflictOrigin,
        created_at: datetime,
        created_by: UUID | None,
        supersedes_id: UUID | None = None,
    ) -> ConflictAssessment:
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            side_a=side_a,
            side_b=side_b,
            origin=origin,
            proposed_type=None,
            conflict_type=None,
            matching_conditions=(),
            differing_conditions=(),
            unknown_conditions=(),
            alternative_explanations=(),
            analysis={},
            status=ConflictStatus.CANDIDATE,
            decision=None,
            decision_rationale=None,
            decided_by=None,
            decided_at=None,
            supersedes_id=supersedes_id,
            is_current=True,
            created_at=created_at,
            created_by=created_by,
        )

    def analysed(self, analysis: ConflictAnalysisRecord) -> ConflictAssessment:
        return replace(
            self,
            proposed_type=analysis.proposed_type,
            matching_conditions=analysis.matching,
            differing_conditions=analysis.differing,
            unknown_conditions=analysis.unknown,
            alternative_explanations=analysis.explanations,
            analysis=analysis.details,
        )


@dataclass(frozen=True, slots=True)
class ConflictAnalysisRecord:
    """What the rules wrote about a pair, in the form it is stored."""

    proposed_type: ConflictType
    matching: Sequence[Mapping[str, Any]]
    differing: Sequence[Mapping[str, Any]]
    unknown: Sequence[Mapping[str, Any]]
    explanations: Sequence[Mapping[str, Any]]
    details: Mapping[str, Any]


@dataclass(frozen=True, slots=True)
class ConflictEvidence:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    conflict_assessment_id: UUID
    evidence_span_id: UUID
    side: str  # "a" or "b"
    evidence_role: EvidenceRole
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class CoverageRecord:
    """What was searched before a gap was named or a hypothesis was proposed."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    corpus_snapshot_id: str
    queries: Sequence[str]
    retrieval_modes: Sequence[str]
    external_sources: Sequence[Mapping[str, Any]]
    papers_considered: int
    limitations: str
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class Hypothesis:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    origin: HypothesisOrigin
    generating_run_id: UUID | None
    statement: str
    motivation: str | None
    null_hypothesis: str | None
    null_not_applicable_reason: str | None
    assumptions: Sequence[str]
    predicted_observation: str | None
    coverage_record_id: UUID | None
    counterevidence_searched_at: datetime | None
    feasibility: Mapping[str, Any]
    basis: Mapping[str, Any]
    status: HypothesisStatus
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime | None = None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class HypothesisEvidence:
    """A link from a hypothesis to a span, a claim or a result, with its role."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    hypothesis_id: UUID
    evidence_role: EvidenceRole
    evidence_span_id: UUID | None
    claim_id: UUID | None
    result_id: UUID | None
    note: str | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class FalsificationCriterion:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    hypothesis_id: UUID
    observable_outcome: str
    decision_rule: str
    experiment_proposal_id: UUID | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class ExperimentProposal:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    hypothesis_id: UUID
    design_summary: str
    condition_set_id: UUID | None
    datasets: Sequence[Mapping[str, Any]]
    metrics: Sequence[Mapping[str, Any]]
    controls: Sequence[str]
    seeds: Sequence[int]
    compute_estimate: Mapping[str, Any]
    status: ProposalStatus
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime | None = None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class ExperimentBaseline:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    experiment_proposal_id: UUID
    baseline_entity_id: UUID
    reported_result_id: UUID | None
    comparability: ComparabilityLevel | None
    notes: str | None
    created_at: datetime
    created_by: UUID | None
