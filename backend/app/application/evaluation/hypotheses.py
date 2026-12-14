"""The hypothesis audit (Metric Definitions §9): structural validity and coverage disclosure of
what a project's research workflows produced, checked by code against the stored records.

Every hypothesis of the project is checked against the requirements of review, and every
gap analysis that finished against its coverage record. Draft runs that failed are counted:
a failed draft produces no hypothesis, so it cannot fail a structural check, and a rate
without them would look better than the workflow is. The result is stored as an evaluation
run; the project is not changed.
"""

from collections import Counter
from collections.abc import Callable
from typing import Protocol
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.analysis.sides import project_scope
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.research.service import RESEARCH
from app.domain.analysis.gaps import GAP_RULES_VERSION
from app.domain.analysis.hypotheses import TEMPLATE_DRAFTER
from app.domain.analysis.models import CoverageRecord
from app.domain.common.ids import new_id
from app.domain.evaluation.hypothesis_metrics import (
    GapCheck,
    HypothesisCheck,
    check_gap_analysis,
    check_hypothesis,
    report,
)
from app.domain.evaluation.retrieval_metrics import RESAMPLES
from app.domain.retrieval.records import EvaluationRun
from app.domain.vocabulary import ResearchWorkflow, RunStatus

SUITE = "hypothesis-structure"
_PAGE = 200


class _Identified(Protocol):
    @property
    def id(self) -> UUID: ...


def _every[T: _Identified](page: Callable[[int, int], list[T]]) -> list[T]:
    """All rows of a paged listing, newest first.

    Rows are never deleted, so a row added while paging can only push older rows back and
    repeat one on the next page; repeats are dropped.
    """
    rows: dict[UUID, T] = {}
    offset = 0
    while True:
        batch = page(_PAGE, offset)
        offset += len(batch)
        for row in batch:
            rows.setdefault(row.id, row)
        if len(batch) < _PAGE:
            return list(rows.values())


class HypothesisAudit:
    def __init__(
        self, uow: UnitOfWorkFactory, *, clock: Clock = utc_now, resamples: int = RESAMPLES
    ) -> None:
        self._uow = uow
        self._clock = clock
        self._resamples = resamples

    def run(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        project_id: UUID,
        *,
        created_by: UUID | None = None,
    ) -> EvaluationRun:
        started = self._clock()
        with self._uow.begin(tenant_id) as uow:
            project_scope(uow, workspace_id, project_id)
            hypotheses = self._hypotheses(uow, project_id)
            gaps, draft_runs = self._runs(uow, project_id)
        outputs = report(hypotheses, gaps, draft_runs=draft_runs, resamples=self._resamples)
        now = self._clock()
        run = EvaluationRun(
            id=new_id(),
            tenant_id=tenant_id,
            suite=SUITE,
            status=RunStatus.SUCCEEDED,
            configuration={
                "structural_validity": "requirements of review (invariant I8)",
                "coverage_disclosure": "a coverage record that states what was searched",
                "bootstrap_resamples": self._resamples,
            },
            inputs={"workspace_id": str(workspace_id), "project_id": str(project_id)},
            outputs=outputs,
            versions={"drafter": TEMPLATE_DRAFTER, "gap_rules": GAP_RULES_VERSION},
            error=None,
            started_at=started,
            finished_at=now,
            created_at=now,
            created_by=created_by,
        )
        with self._uow.begin(tenant_id) as uow:
            uow.retrieval.add_evaluation_run(run)
        return run

    @staticmethod
    def _coverage(
        uow: UnitOfWork, project_id: UUID, record_id: UUID | None
    ) -> CoverageRecord | None:
        return uow.analysis.get_coverage(project_id, record_id) if record_id else None

    def _hypotheses(self, uow: UnitOfWork, project_id: UUID) -> list[HypothesisCheck]:
        listed = _every(
            lambda limit, offset: uow.analysis.list_hypotheses(
                project_id, status=None, limit=limit, offset=offset
            )
        )
        return [
            check_hypothesis(
                hypothesis,
                len(uow.analysis.list_criteria(hypothesis.id)),
                self._coverage(uow, project_id, hypothesis.coverage_record_id),
            )
            for hypothesis in listed
        ]

    def _runs(self, uow: UnitOfWork, project_id: UUID) -> tuple[list[GapCheck], dict[str, int]]:
        gaps: list[GapCheck] = []
        for run in _every(
            lambda limit, offset: uow.retrieval.list_runs(
                RESEARCH, project_id, limit, offset, workflow=ResearchWorkflow.GAP_ANALYSIS
            )
        ):
            if run.status is not RunStatus.SUCCEEDED:
                continue
            outputs = run.outputs or {}
            record = outputs.get("coverage_record_id")
            gaps.append(
                check_gap_analysis(
                    run.id,
                    outputs,
                    self._coverage(uow, project_id, UUID(record) if record else None),
                )
            )
        drafts = Counter(
            run.status.value
            for run in _every(
                lambda limit, offset: uow.retrieval.list_runs(
                    RESEARCH, project_id, limit, offset, workflow=ResearchWorkflow.HYPOTHESIS_DRAFT
                )
            )
        )
        return gaps, dict(drafts)
