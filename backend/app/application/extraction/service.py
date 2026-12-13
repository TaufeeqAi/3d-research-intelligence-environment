"""Reading what extraction produced: runs with their provenance, research questions, reported
results with their experiments and conditions, and the entity registry."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from uuid import UUID

from app.application.access import check_page, open_workspace
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.analysis.comparability import (
    Comparability,
    ReportedResult,
    StatedCondition,
    compare,
)
from app.domain.common.errors import NotFoundError
from app.domain.extraction.models import (
    Condition,
    Entity,
    EvidenceLink,
    Experiment,
    ExtractionRun,
    ResearchQuestion,
    Result,
)
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.models import Paper, PaperVersion
from app.domain.vocabulary import EntityType, MetricDirection, ReviewStatus


@dataclass(frozen=True, slots=True)
class QuestionRecord:
    question: ResearchQuestion
    evidence: list[EvidenceLink]


@dataclass(frozen=True, slots=True)
class ResultRecord:
    result: Result
    experiment: Experiment
    conditions: list[Condition]
    metric: Entity | None
    subject: Entity | None
    evidence: list[EvidenceLink]


@dataclass(frozen=True, slots=True)
class ProjectResult:
    record: ResultRecord
    paper: Paper
    version: PaperVersion
    # Against the chosen reference result; None for the reference itself or without one.
    comparability: Comparability | None = None


@dataclass(frozen=True, slots=True)
class ProjectResults:
    # Every metric the project's results use, with how many results use it, most used first.
    metrics: list[tuple[Entity, int]]
    metric: Entity | None
    rows: list[ProjectResult]
    reference: ProjectResult | None


def reported(record: ResultRecord) -> ReportedResult:
    """What the comparability rules need to know about a result."""
    return ReportedResult(
        metric_id=record.result.metric_entity_id,
        metric_name=record.metric.canonical_name if record.metric else None,
        value_origin=record.result.value_origin,
        conditions={
            condition.key: StatedCondition(
                condition.value_text, condition.unit, condition.value_source
            )
            for condition in record.conditions
        },
        conditions_accepted=record.experiment.review_status.is_accepted,
    )


def _best_first(row: ProjectResult) -> tuple[int, Decimal, str]:
    """Best reported value first by the metric's direction; values without a number last."""
    result = row.record.result
    if result.value_numeric is None:
        return (1, Decimal(0), row.paper.title)
    value = result.value_numeric
    if result.direction is MetricDirection.HIGHER_IS_BETTER:
        value = -value
    return (0, value, row.paper.title)


@dataclass(frozen=True, slots=True)
class EntityRecord:
    entity: Entity
    mention_count: int = 0


class ExtractionReadService:
    def __init__(self, uow: UnitOfWorkFactory) -> None:
        self._uow = uow

    def list_runs(
        self, principal: Principal, workspace_id: UUID, version_id: UUID
    ) -> list[ExtractionRun]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._version(uow, workspace_id, version_id)
            return uow.extraction.list_runs(workspace_id, version_id)

    def get_run(self, principal: Principal, workspace_id: UUID, run_id: UUID) -> ExtractionRun:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            run = uow.extraction.get_run(workspace_id, run_id)
            if run is None:
                raise NotFoundError("extraction run", run_id)
            return run

    def research_questions(
        self, principal: Principal, workspace_id: UUID, version_id: UUID
    ) -> list[QuestionRecord]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._version(uow, workspace_id, version_id)
            questions = uow.extraction.list_research_questions(workspace_id, version_id)
            links = _by_owner(
                uow.extraction.list_links("research_question_evidence", [q.id for q in questions])
            )
            return [QuestionRecord(q, links.get(q.id, [])) for q in questions]

    def results(
        self, principal: Principal, workspace_id: UUID, version_id: UUID
    ) -> list[ResultRecord]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._version(uow, workspace_id, version_id)
            return result_records(uow, workspace_id, [version_id])

    def project_results(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        metric_id: UUID | None = None,
        reference_result_id: UUID | None = None,
    ) -> ProjectResults:
        """The results reported by the latest version of each paper in a project, for one
        metric, best first; with a reference result, each row's comparability with it.

        Without ``metric_id`` the most used metric is shown. Rejected and superseded
        results are left out.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if uow.identity.get_project(workspace_id, project_id) is None:
                raise NotFoundError("project", project_id)
            papers = {paper.id: paper for paper in uow.identity.list_project_papers(project_id)}
            rows = [
                ProjectResult(record, papers[paper_id], version)
                for paper_id, version, record in latest_results(uow, workspace_id, list(papers))
            ]

        entities = {row.record.metric.id: row.record.metric for row in rows if row.record.metric}
        counts = Counter(row.record.result.metric_entity_id for row in rows)
        metrics = sorted(
            ((entities[i], n) for i, n in counts.items() if i in entities),
            key=lambda item: (-item[1], item[0].canonical_name.lower()),
        )
        if metric_id is not None and metric_id not in entities:
            raise NotFoundError("metric in this project's results", metric_id)
        metric = entities[metric_id] if metric_id else (metrics[0][0] if metrics else None)
        shown = sorted(
            (row for row in rows if metric and row.record.result.metric_entity_id == metric.id),
            key=_best_first,
        )
        if reference_result_id is None:
            return ProjectResults(metrics, metric, shown, None)
        reference = next((r for r in shown if r.record.result.id == reference_result_id), None)
        if reference is None:
            raise NotFoundError("result in this table", reference_result_id)
        base = reported(reference.record)
        compared = [
            row
            if row is reference
            else ProjectResult(
                row.record, row.paper, row.version, compare(base, reported(row.record))
            )
            for row in shown
        ]
        return ProjectResults(metrics, metric, compared, compared[shown.index(reference)])

    def list_entities(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        entity_type: EntityType | None = None,
        query: str | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EntityRecord]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            entities = uow.extraction.list_entities(
                workspace_id,
                entity_type=entity_type,
                query=(query or "").strip() or None,
                limit=limit,
                offset=offset,
            )
            counts = uow.extraction.mention_counts([e.id for e in entities])
            return [EntityRecord(e, counts.get(e.id, 0)) for e in entities]

    @staticmethod
    def _version(uow: UnitOfWork, workspace_id: UUID, version_id: UUID) -> None:
        if uow.library.get_version(workspace_id, version_id) is None:
            raise NotFoundError("paper version", version_id)


def result_records(
    uow: UnitOfWork, workspace_id: UUID, version_ids: Sequence[UUID]
) -> list[ResultRecord]:
    """The results of these paper versions with their experiments, conditions, entities and
    evidence, read in a fixed number of queries."""
    results = uow.extraction.results_of_versions(workspace_id, version_ids)
    if not results:
        return []
    experiments = {
        e.id: e for e in uow.extraction.experiments_of_versions(workspace_id, version_ids)
    }
    condition_sets = {e.condition_set_id for e in experiments.values() if e.condition_set_id}
    conditions: dict[UUID, list[Condition]] = {}
    for condition in uow.extraction.list_conditions(condition_sets):
        conditions.setdefault(condition.condition_set_id, []).append(condition)
    entity_ids = {r.metric_entity_id for r in results} | {
        r.subject_entity_id for r in results if r.subject_entity_id
    }
    entities = uow.extraction.get_entities(entity_ids)
    links = _by_owner(uow.extraction.list_links("result_evidence", [r.id for r in results]))
    order = {version_id: index for index, version_id in enumerate(version_ids)}
    records: list[ResultRecord] = []
    for result in sorted(results, key=lambda r: (order.get(r.paper_version_id, 0), r.id)):
        experiment = experiments[result.experiment_id]
        records.append(
            ResultRecord(
                result=result,
                experiment=experiment,
                conditions=conditions.get(experiment.condition_set_id, [])
                if experiment.condition_set_id
                else [],
                metric=entities.get(result.metric_entity_id),
                subject=entities.get(result.subject_entity_id)
                if result.subject_entity_id
                else None,
                evidence=links.get(result.id, []),
            )
        )
    return records


def latest_results(
    uow: UnitOfWork, workspace_id: UUID, paper_ids: Sequence[UUID]
) -> list[tuple[UUID, PaperVersion, ResultRecord]]:
    """The results reported by the latest version of each paper, in the papers' order, with
    the paper and the version. Rejected and superseded results are left out."""
    latest = uow.library.latest_versions(workspace_id, paper_ids)
    pairs = [(paper_id, latest[paper_id]) for paper_id in paper_ids if paper_id in latest]
    by_version = {version.id: (paper_id, version) for paper_id, version in pairs}
    return [
        (*by_version[record.result.paper_version_id], record)
        for record in result_records(uow, workspace_id, [version.id for _, version in pairs])
        if record.result.review_status is not ReviewStatus.REJECTED
        and record.result.superseded_by_id is None
    ]


def _by_owner(links: list[EvidenceLink]) -> dict[UUID, list[EvidenceLink]]:
    grouped: dict[UUID, list[EvidenceLink]] = {}
    for link in links:
        grouped.setdefault(link.owner_id, []).append(link)
    return grouped
