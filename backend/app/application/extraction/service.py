"""Reading what extraction produced: runs with their provenance, research questions, reported
results with their experiments and conditions, and the entity registry."""

from dataclasses import dataclass
from uuid import UUID

from app.application.access import check_page, open_workspace
from app.application.ports import UnitOfWork, UnitOfWorkFactory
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
from app.domain.vocabulary import EntityType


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
            results = uow.extraction.list_results(workspace_id, version_id)
            experiments = {
                e.id: e for e in uow.extraction.list_experiments(workspace_id, version_id)
            }
            condition_sets = {
                e.condition_set_id for e in experiments.values() if e.condition_set_id
            }
            conditions: dict[UUID, list[Condition]] = {}
            for condition in uow.extraction.list_conditions(condition_sets):
                conditions.setdefault(condition.condition_set_id, []).append(condition)
            entity_ids = {r.metric_entity_id for r in results} | {
                r.subject_entity_id for r in results if r.subject_entity_id
            }
            entities = uow.extraction.get_entities(entity_ids)
            links = _by_owner(uow.extraction.list_links("result_evidence", [r.id for r in results]))
            records: list[ResultRecord] = []
            for result in results:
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


def _by_owner(links: list[EvidenceLink]) -> dict[UUID, list[EvidenceLink]]:
    grouped: dict[UUID, list[EvidenceLink]] = {}
    for link in links:
        grouped.setdefault(link.owner_id, []).append(link)
    return grouped
