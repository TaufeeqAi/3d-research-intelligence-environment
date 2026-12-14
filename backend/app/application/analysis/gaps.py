"""Candidate research gaps of a project (workflow E, requirement E2).

A gap analysis compares the extracted results of the project's papers (``gaps-1``) and lists
the cells nobody reported: a method that reports a metric elsewhere but not on a dataset where
other methods report it. Each candidate is then checked against the text of the same papers
with a keyword search for passages that name both the method and the dataset, because a
result that extraction missed is the commonest reason for an empty cell.

What was searched is recorded with every analysis, as a research run and a coverage record,
and shown with every candidate. "Not found in these papers" is never presented as "not done".
"""

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.analysis.sides import project_scope, result_sides
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.application.research.service import RESEARCH
from app.application.retrieval.service import Corpus, RetrievalService
from app.domain.analysis.conflicts import ResultSide
from app.domain.analysis.gaps import (
    GAP_RULES_VERSION,
    MAX_GAPS,
    CandidateGap,
    Observation,
    find_gaps,
    gap_limitations,
    setting_key,
)
from app.domain.analysis.models import CoverageRecord
from app.domain.common.errors import NotFoundError
from app.domain.common.ids import new_id
from app.domain.graph.linking import find_names
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.retrieval.models import IndexScope, RetrievalMode
from app.domain.retrieval.records import RunRecord
from app.domain.vocabulary import RefType, ResearchWorkflow

_EXCERPT = 320
TEXT_CHECK_LIMITATION = (
    "Each candidate's text check is a keyword search of the same papers for passages that "
    "name both the method and the dataset; a paper that uses another name is not found."
)
NO_CANDIDATES = (
    "No candidate gap was found in the extracted results of the searched papers. This does "
    "not mean the coverage is complete: only extracted results were compared."
)


@dataclass(frozen=True, slots=True)
class GapSettings:
    max_gaps: int = MAX_GAPS
    text_check_top_k: int = 5


def observation(side: ResultSide) -> Observation | None:
    """A result's place in the coverage matrix; None without a method or a dataset."""
    dataset = side.condition("dataset")
    if side.subject_id is None or side.subject_name is None:
        return None
    if dataset is None or not dataset.has_value or not (dataset.value_text or "").strip():
        return None
    label = (dataset.value_text or "").strip()
    return Observation(
        result_id=side.result_id,
        paper_id=side.paper_id,
        subject_id=side.subject_id,
        subject_name=side.subject_name,
        setting=setting_key(label),
        setting_label=label,
        metric_id=side.metric_id,
        metric_name=side.metric_name,
        value_text=side.value_text,
        value_numeric=side.value_numeric,
        direction=side.direction,
    )


def _names(text: str, name: str) -> bool:
    return bool(find_names(text, {new_id(): [name]}, RefType.ENTITY.value))


class GapService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        retrieval: RetrievalService,
        *,
        settings: GapSettings | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._retrieval = retrieval
        self._settings = settings or GapSettings()
        self._clock = clock

    def versions(self) -> dict[str, Any]:
        return {
            "gap_rules": GAP_RULES_VERSION,
            "chunker": self._retrieval.settings.chunker_version,
        }

    # ------------------------------------------------------------------------- reads
    def get(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, run_id: UUID
    ) -> RunRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            run = uow.retrieval.get_run(
                RESEARCH, project_id, run_id, workflow=ResearchWorkflow.GAP_ANALYSIS
            )
            if run is None:
                raise NotFoundError("gap analysis", run_id)
            return run

    def list_runs(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, limit: int, offset: int
    ) -> list[RunRecord]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            return uow.retrieval.list_runs(
                RESEARCH, project_id, limit, offset, workflow=ResearchWorkflow.GAP_ANALYSIS
            )

    # ---------------------------------------------------------------------- analysis
    def analyse(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        metric_id: UUID | None = None,
    ) -> RunRecord:
        """Find the candidate gaps and record what was searched to find them."""
        settings = self._settings
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            scope = project_scope(uow, workspace_id, project_id)
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            sides = result_sides(uow, workspace_id, scope)
            metric_name = next((s.metric_name for s in sides if s.metric_id == metric_id), None)
            if metric_id is not None and metric_name is None:
                raise NotFoundError("metric in this project's results", metric_id)
            observations = [o for o in map(observation, sides) if o is not None]
            coverage = find_gaps(observations, metric_id=metric_id, limit=settings.max_gaps)
            index_scope = IndexScope(principal.tenant_id, workspace_id)
            checks = [
                self._text_check(uow, index_scope, corpus, gap) for gap in coverage.candidates
            ]

            now = self._clock()
            papers_indexed = len({paper for paper, _, _ in corpus.indexed})
            limitations = [gap_limitations(papers_indexed, metric=metric_name)]
            if coverage.candidates:
                limitations.append(TEXT_CHECK_LIMITATION)
            unplaced = len(sides) - len(observations)
            if unplaced:
                limitations.append(
                    f"{unplaced} of the {len(sides)} results name no method or no dataset and "
                    "could not be placed in the comparison."
                )
            record = CoverageRecord(
                id=new_id(),
                tenant_id=principal.tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                corpus_snapshot_id=corpus.snapshot_id,
                queries=tuple(check["query"] for check in checks),
                retrieval_modes=("extracted_results", RetrievalMode.KEYWORD.value),
                external_sources=(),
                papers_considered=papers_indexed,
                limitations=" ".join(limitations),
                created_at=now,
                created_by=principal.user_id,
            )
            uow.analysis.add_coverage(record)
            run = RunRecord.start(
                tenant_id=principal.tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                configuration={
                    "rules": GAP_RULES_VERSION,
                    "max_gaps": settings.max_gaps,
                    "text_check_top_k": settings.text_check_top_k,
                },
                inputs={"metric_id": str(metric_id) if metric_id else None},
                versions=self.versions(),
                now=now,
                created_by=principal.user_id,
                workflow=ResearchWorkflow.GAP_ANALYSIS,
            )
            uow.retrieval.add_run(RESEARCH, run)
            outputs = {
                "rules": GAP_RULES_VERSION,
                "metric": {"id": str(metric_id), "name": metric_name} if metric_id else None,
                "counts": coverage.counts(),
                "results_unplaced": unplaced,
                "candidates": [
                    {"index": index, **gap.as_json(), "text_check": check}
                    for index, (gap, check) in enumerate(
                        zip(coverage.candidates, checks, strict=True)
                    )
                ],
                "note": None if coverage.candidates else NO_CANDIDATES,
                "coverage_record_id": str(record.id),
                "scope": {
                    **corpus.as_json(),
                    "papers_with_results": coverage.papers_with_results,
                    "external_sources": [],
                },
                "limitations": limitations,
            }
            finished = run.succeeded(outputs, now)
            uow.retrieval.finish_run(RESEARCH, finished)
            uow.activity.record(
                actor=principal,
                action="gap_analysis.completed",
                object_type="research_run",
                object_id=run.id,
                workspace_id=workspace_id,
                project_id=project_id,
                after={
                    "candidates": len(coverage.candidates),
                    "truncated": coverage.truncated,
                    "coverage_record_id": str(record.id),
                },
            )
            return finished

    def _text_check(
        self, uow: UnitOfWork, scope: IndexScope, corpus: Corpus, gap: CandidateGap
    ) -> dict[str, Any]:
        """Passages of the searched papers that name both the method and the dataset."""
        query = f"{gap.subject_name} {gap.setting_label}"
        retrieved = self._retrieval.retrieve(
            uow,
            scope,
            corpus,
            query,
            mode=RetrievalMode.KEYWORD,
            top_k=self._settings.text_check_top_k,
            use_planner=False,
            use_reranker=False,
        )
        mentions = [
            hit
            for hit in retrieved.hits
            if _names(hit.chunk.text, gap.subject_name)
            and _names(hit.chunk.text, gap.setting_label)
        ]
        return {
            "query": query,
            "status": "mentioned_without_result" if mentions else "no_mention_found",
            "passages_searched": len(retrieved.hits),
            "mentions": [
                {
                    "chunk_id": str(hit.chunk.id),
                    "paper_id": str(hit.paper_id),
                    "paper_title": hit.paper_title,
                    "version_label": hit.version_label,
                    "section": hit.chunk.heading_text,
                    "page_start": hit.chunk.page_start,
                    "page_end": hit.chunk.page_end,
                    "excerpt": hit.chunk.text[:_EXCERPT],
                }
                for hit in mentions
            ],
        }
