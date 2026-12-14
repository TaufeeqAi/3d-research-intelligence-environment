"""Research analysis of a project in PostgreSQL: conflict assessments, coverage records,
hypotheses with their evidence, criteria and experiment proposals, and human reviews.

The database enforces the rules a reviewer relies on (migration 0007): lifecycles, final
decisions, no edits under review, nothing deleted that is history. Updates here are
optimistic: a row is written only if nobody changed it since it was read.
"""

from collections.abc import Collection, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, delete, func, insert, or_, select, update

from app.domain.analysis.models import (
    ConflictAssessment,
    ConflictEvidence,
    CoverageRecord,
    ExperimentBaseline,
    ExperimentProposal,
    FalsificationCriterion,
    Hypothesis,
    HypothesisEvidence,
    SideRef,
)
from app.domain.graph.models import HumanReview
from app.domain.vocabulary import (
    ConflictOrigin,
    ConflictSideType,
    ConflictStatus,
    ConflictType,
    HypothesisStatus,
    ReviewableType,
)
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.analysis import (
    conflict_assessment_evidence,
    conflict_assessments,
    coverage_records,
    experiment_baselines,
    experiment_proposals,
    falsification_criteria,
    human_reviews,
    hypotheses,
    hypothesis_evidence,
)
from app.infrastructure.postgres.tables.extraction import condition_sets, conditions

# Columns of a conflict assessment that may change after it is written.
_CONFLICT_MUTABLE = (
    "proposed_type", "conflict_type", "matching_conditions", "differing_conditions",
    "unknown_conditions", "alternative_explanations", "analysis", "status", "decision",
    "decision_rationale", "decided_by", "decided_at",
)  # fmt: skip
_HYPOTHESIS_MUTABLE = (
    "statement", "motivation", "null_hypothesis", "null_not_applicable_reason", "assumptions",
    "predicted_observation", "coverage_record_id", "counterevidence_searched_at", "feasibility",
    "basis", "status",
)  # fmt: skip


def _conflict(row: Any) -> ConflictAssessment:
    m = row._mapping
    return ConflictAssessment(
        id=m["id"],
        tenant_id=m["tenant_id"],
        workspace_id=m["workspace_id"],
        project_id=m["project_id"],
        side_a=SideRef(ConflictSideType(m["side_a_type"]), m["side_a_id"]),
        side_b=SideRef(ConflictSideType(m["side_b_type"]), m["side_b_id"]),
        origin=ConflictOrigin(m["origin"]),
        proposed_type=ConflictType(m["proposed_type"]) if m["proposed_type"] else None,
        conflict_type=ConflictType(m["conflict_type"]) if m["conflict_type"] else None,
        matching_conditions=tuple(m["matching_conditions"]),
        differing_conditions=tuple(m["differing_conditions"]),
        unknown_conditions=tuple(m["unknown_conditions"]),
        alternative_explanations=tuple(m["alternative_explanations"]),
        analysis=dict(m["analysis"]),
        status=ConflictStatus(m["status"]),
        decision=m["decision"],
        decision_rationale=m["decision_rationale"],
        decided_by=m["decided_by"],
        decided_at=m["decided_at"],
        supersedes_id=m["supersedes_id"],
        is_current=m["is_current"],
        created_at=m["created_at"],
        created_by=m["created_by"],
        updated_at=m["updated_at"],
        row_version=m["row_version"],
    )


def _conflict_values(a: ConflictAssessment) -> dict[str, Any]:
    return {
        "id": a.id,
        "tenant_id": a.tenant_id,
        "workspace_id": a.workspace_id,
        "project_id": a.project_id,
        "side_a_type": a.side_a.side_type.value,
        "side_a_id": a.side_a.side_id,
        "side_b_type": a.side_b.side_type.value,
        "side_b_id": a.side_b.side_id,
        "pair_key": a.pair_key,
        "origin": a.origin.value,
        "proposed_type": a.proposed_type.value if a.proposed_type else None,
        "conflict_type": a.conflict_type.value if a.conflict_type else None,
        "matching_conditions": list(a.matching_conditions),
        "differing_conditions": list(a.differing_conditions),
        "unknown_conditions": list(a.unknown_conditions),
        "alternative_explanations": list(a.alternative_explanations),
        "analysis": dict(a.analysis),
        "status": a.status.value,
        "decision": a.decision,
        "decision_rationale": a.decision_rationale,
        "decided_by": a.decided_by,
        "decided_at": a.decided_at,
        "supersedes_id": a.supersedes_id,
        "is_current": a.is_current,
        "created_at": a.created_at,
        "created_by": a.created_by,
    }


class PostgresAnalysisRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # -------------------------------------------------------------------- conflicts
    def lock_conflicts(self, project_id: UUID) -> None:
        self._connection.execute(
            select(func.pg_advisory_xact_lock(func.hashtextextended(f"conflicts:{project_id}", 0)))
        )

    def add_conflict(self, assessment: ConflictAssessment) -> None:
        self._connection.execute(insert(conflict_assessments).values(_conflict_values(assessment)))

    def get_conflict(self, project_id: UUID, assessment_id: UUID) -> ConflictAssessment | None:
        row = self._connection.execute(
            select(conflict_assessments).where(
                conflict_assessments.c.project_id == project_id,
                conflict_assessments.c.id == assessment_id,
            )
        ).one_or_none()
        return _conflict(row) if row else None

    def current_conflict(self, project_id: UUID, pair_key: str) -> ConflictAssessment | None:
        row = self._connection.execute(
            select(conflict_assessments).where(
                conflict_assessments.c.project_id == project_id,
                conflict_assessments.c.pair_key == pair_key,
                conflict_assessments.c.is_current,
            )
        ).one_or_none()
        return _conflict(row) if row else None

    def current_pair_keys(self, project_id: UUID) -> set[str]:
        return set(
            self._connection.execute(
                select(conflict_assessments.c.pair_key).where(
                    conflict_assessments.c.project_id == project_id,
                    conflict_assessments.c.is_current,
                )
            ).scalars()
        )

    def list_conflicts(
        self,
        project_id: UUID,
        *,
        status: ConflictStatus | None,
        conflict_type: ConflictType | None,
        origin: ConflictOrigin | None,
        side_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[ConflictAssessment]:
        c = conflict_assessments.c
        query = select(conflict_assessments).where(c.project_id == project_id, c.is_current)
        if status is not None:
            query = query.where(c.status == status.value)
        if conflict_type is not None:
            shown_type = func.coalesce(c.conflict_type, c.proposed_type)
            query = query.where(shown_type == conflict_type.value)
        if origin is not None:
            query = query.where(c.origin == origin.value)
        if side_id is not None:
            query = query.where(or_(c.side_a_id == side_id, c.side_b_id == side_id))
        rows = self._connection.execute(
            query.order_by(c.created_at.desc(), c.id.desc()).limit(limit).offset(offset)
        )
        return [_conflict(row) for row in rows]

    def update_conflict(self, assessment: ConflictAssessment) -> ConflictAssessment | None:
        values = _conflict_values(assessment)
        row = self._connection.execute(
            update(conflict_assessments)
            .where(
                conflict_assessments.c.id == assessment.id,
                conflict_assessments.c.row_version == assessment.row_version,
            )
            .values({name: values[name] for name in _CONFLICT_MUTABLE})
            .returning(conflict_assessments)
        ).one_or_none()
        return _conflict(row) if row else None

    def replace_conflict(self, assessment: ConflictAssessment) -> bool:
        result = self._connection.execute(
            update(conflict_assessments)
            .where(
                conflict_assessments.c.id == assessment.id,
                conflict_assessments.c.row_version == assessment.row_version,
                conflict_assessments.c.is_current,
            )
            .values(is_current=False)
        )
        return result.rowcount == 1

    def conflict_history(self, project_id: UUID, assessment_id: UUID) -> list[ConflictAssessment]:
        pair = (
            select(conflict_assessments.c.pair_key)
            .where(
                conflict_assessments.c.project_id == project_id,
                conflict_assessments.c.id == assessment_id,
            )
            .scalar_subquery()
        )
        rows = self._connection.execute(
            select(conflict_assessments)
            .where(
                conflict_assessments.c.project_id == project_id,
                conflict_assessments.c.pair_key == pair,
            )
            .order_by(conflict_assessments.c.created_at, conflict_assessments.c.id)
        )
        return [_conflict(row) for row in rows]

    def add_conflict_evidence(self, links: Sequence[ConflictEvidence]) -> None:
        if links:
            self._connection.execute(
                insert(conflict_assessment_evidence).values(
                    [to_values(link, conflict_assessment_evidence) for link in links]
                )
            )

    def list_conflict_evidence(self, assessment_id: UUID) -> list[ConflictEvidence]:
        rows = self._connection.execute(
            select(conflict_assessment_evidence)
            .where(conflict_assessment_evidence.c.conflict_assessment_id == assessment_id)
            .order_by(conflict_assessment_evidence.c.side, conflict_assessment_evidence.c.id)
        )
        return [to_model(ConflictEvidence, row) for row in rows]

    # --------------------------------------------------------------------- coverage
    def add_coverage(self, record: CoverageRecord) -> None:
        self._connection.execute(
            insert(coverage_records).values(to_values(record, coverage_records))
        )

    def get_coverage(self, project_id: UUID, record_id: UUID) -> CoverageRecord | None:
        row = self._connection.execute(
            select(coverage_records).where(
                coverage_records.c.project_id == project_id, coverage_records.c.id == record_id
            )
        ).one_or_none()
        return to_model(CoverageRecord, row) if row else None

    # ------------------------------------------------------------------- hypotheses
    def add_hypothesis(self, hypothesis: Hypothesis) -> None:
        self._connection.execute(insert(hypotheses).values(to_values(hypothesis, hypotheses)))

    def get_hypothesis(self, project_id: UUID, hypothesis_id: UUID) -> Hypothesis | None:
        row = self._connection.execute(
            select(hypotheses).where(
                hypotheses.c.project_id == project_id, hypotheses.c.id == hypothesis_id
            )
        ).one_or_none()
        return to_model(Hypothesis, row) if row else None

    def list_hypotheses(
        self,
        project_id: UUID,
        *,
        status: HypothesisStatus | None,
        limit: int,
        offset: int,
    ) -> list[Hypothesis]:
        query = select(hypotheses).where(hypotheses.c.project_id == project_id)
        if status is not None:
            query = query.where(hypotheses.c.status == status.value)
        rows = self._connection.execute(
            query.order_by(hypotheses.c.created_at.desc(), hypotheses.c.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return [to_model(Hypothesis, row) for row in rows]

    def update_hypothesis(self, hypothesis: Hypothesis) -> Hypothesis | None:
        values = to_values(hypothesis, hypotheses)
        row = self._connection.execute(
            update(hypotheses)
            .where(
                hypotheses.c.id == hypothesis.id,
                hypotheses.c.row_version == hypothesis.row_version,
            )
            .values({name: values[name] for name in _HYPOTHESIS_MUTABLE})
            .returning(hypotheses)
        ).one_or_none()
        return to_model(Hypothesis, row) if row else None

    def add_hypothesis_evidence(self, links: Sequence[HypothesisEvidence]) -> None:
        if links:
            self._connection.execute(
                insert(hypothesis_evidence).values(
                    [to_values(link, hypothesis_evidence) for link in links]
                )
            )

    def list_hypothesis_evidence(self, hypothesis_id: UUID) -> list[HypothesisEvidence]:
        rows = self._connection.execute(
            select(hypothesis_evidence)
            .where(hypothesis_evidence.c.hypothesis_id == hypothesis_id)
            .order_by(hypothesis_evidence.c.created_at, hypothesis_evidence.c.id)
        )
        return [to_model(HypothesisEvidence, row) for row in rows]

    def delete_hypothesis_evidence(self, hypothesis_id: UUID, link_id: UUID) -> bool:
        result = self._connection.execute(
            delete(hypothesis_evidence).where(
                hypothesis_evidence.c.hypothesis_id == hypothesis_id,
                hypothesis_evidence.c.id == link_id,
            )
        )
        return result.rowcount == 1

    def add_criterion(self, criterion: FalsificationCriterion) -> None:
        self._connection.execute(
            insert(falsification_criteria).values(to_values(criterion, falsification_criteria))
        )

    def list_criteria(self, hypothesis_id: UUID) -> list[FalsificationCriterion]:
        rows = self._connection.execute(
            select(falsification_criteria)
            .where(falsification_criteria.c.hypothesis_id == hypothesis_id)
            .order_by(falsification_criteria.c.created_at, falsification_criteria.c.id)
        )
        return [to_model(FalsificationCriterion, row) for row in rows]

    def delete_criterion(self, hypothesis_id: UUID, criterion_id: UUID) -> bool:
        result = self._connection.execute(
            delete(falsification_criteria).where(
                falsification_criteria.c.hypothesis_id == hypothesis_id,
                falsification_criteria.c.id == criterion_id,
            )
        )
        return result.rowcount == 1

    def add_proposal(self, proposal: ExperimentProposal) -> None:
        self._connection.execute(
            insert(experiment_proposals).values(to_values(proposal, experiment_proposals))
        )

    def list_proposals(self, hypothesis_id: UUID) -> list[ExperimentProposal]:
        rows = self._connection.execute(
            select(experiment_proposals)
            .where(experiment_proposals.c.hypothesis_id == hypothesis_id)
            .order_by(experiment_proposals.c.created_at, experiment_proposals.c.id)
        )
        return [to_model(ExperimentProposal, row) for row in rows]

    def delete_proposal(self, hypothesis_id: UUID, proposal_id: UUID) -> bool:
        found = self._connection.execute(
            select(experiment_proposals.c.condition_set_id).where(
                experiment_proposals.c.hypothesis_id == hypothesis_id,
                experiment_proposals.c.id == proposal_id,
            )
        ).one_or_none()
        if found is None:
            return False
        self._connection.execute(
            delete(experiment_baselines).where(
                experiment_baselines.c.experiment_proposal_id == proposal_id
            )
        )
        self._connection.execute(
            update(falsification_criteria)
            .where(falsification_criteria.c.experiment_proposal_id == proposal_id)
            .values(experiment_proposal_id=None)
        )
        self._connection.execute(
            delete(experiment_proposals).where(experiment_proposals.c.id == proposal_id)
        )
        if found.condition_set_id is not None:
            self._connection.execute(
                delete(conditions).where(conditions.c.condition_set_id == found.condition_set_id)
            )
            self._connection.execute(
                delete(condition_sets).where(condition_sets.c.id == found.condition_set_id)
            )
        return True

    def add_baselines(self, baselines: Sequence[ExperimentBaseline]) -> None:
        if baselines:
            self._connection.execute(
                insert(experiment_baselines).values(
                    [to_values(item, experiment_baselines) for item in baselines]
                )
            )

    def list_baselines(self, proposal_ids: Collection[UUID]) -> list[ExperimentBaseline]:
        if not proposal_ids:
            return []
        rows = self._connection.execute(
            select(experiment_baselines)
            .where(experiment_baselines.c.experiment_proposal_id.in_(list(proposal_ids)))
            .order_by(experiment_baselines.c.created_at, experiment_baselines.c.id)
        )
        return [to_model(ExperimentBaseline, row) for row in rows]

    # ---------------------------------------------------------------------- reviews
    def add_review(self, review: HumanReview) -> None:
        self._connection.execute(insert(human_reviews).values(to_values(review, human_reviews)))

    def list_reviews(self, object_type: ReviewableType, object_id: UUID) -> list[HumanReview]:
        rows = self._connection.execute(
            select(human_reviews)
            .where(
                human_reviews.c.object_type == object_type.value,
                human_reviews.c.object_id == object_id,
            )
            .order_by(human_reviews.c.created_at, human_reviews.c.id)
        )
        return [to_model(HumanReview, row) for row in rows]
