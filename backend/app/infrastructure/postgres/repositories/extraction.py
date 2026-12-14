from collections.abc import Collection, Mapping, Sequence
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, Table, func, insert, or_, select, update
from sqlalchemy.dialects.postgresql import insert as upsert

from app.domain.claims.models import Claim
from app.domain.common.ids import new_id
from app.domain.extraction.models import (
    Condition,
    ConditionSet,
    Entity,
    EntityAlias,
    EntityMentionRecord,
    EvidenceLink,
    Experiment,
    ExtractionRun,
    ResearchQuestion,
    Result,
)
from app.domain.vocabulary import EntityStatus, EntityType, ReviewStatus, RunStatus
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.entities import (
    entities,
    entity_aliases,
    entity_mentions,
    relationship_evidence,
)
from app.infrastructure.postgres.tables.experiments import (
    experiment_evidence,
    experiments,
    result_evidence,
    results,
)
from app.infrastructure.postgres.tables.extraction import (
    claim_entities,
    condition_sets,
    conditions,
    extraction_runs,
    research_question_evidence,
    research_questions,
)
from app.infrastructure.postgres.tables.governance import (
    model_registry,
    prompt_registry,
    schema_registry,
)
from app.infrastructure.postgres.tables.publications import parse_runs

# Evidence link tables and the column naming the linked item, by the name callers use.
_LINK_TABLES: dict[str, tuple[Table, str]] = {
    "research_question_evidence": (research_question_evidence, "research_question_id"),
    "experiment_evidence": (experiment_evidence, "experiment_id"),
    "result_evidence": (result_evidence, "result_id"),
    "relationship_evidence": (relationship_evidence, "relationship_id"),
}
_REVIEWED_TABLES: dict[str, Table] = {
    "research_questions": research_questions,
    "experiments": experiments,
    "results": results,
}


# The comparison key of entity names (lowercase letters and digits only), in SQL. It must
# agree with ``app.domain.extraction.verification.name_key``.
def _sql_key(column: Any) -> Any:
    return func.regexp_replace(func.lower(column), "[^a-z0-9]", "", "g")


class PostgresExtractionRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ------------------------------------------------------------------------ runs
    def add_run(self, run: ExtractionRun) -> None:
        self._connection.execute(insert(extraction_runs).values(to_values(run, extraction_runs)))

    def get_run(self, workspace_id: UUID, run_id: UUID) -> ExtractionRun | None:
        row = self._connection.execute(
            select(extraction_runs).where(
                extraction_runs.c.workspace_id == workspace_id, extraction_runs.c.id == run_id
            )
        ).one_or_none()
        return to_model(ExtractionRun, row) if row else None

    def find_succeeded_run(self, parse_run_id: UUID, config_hash: str) -> ExtractionRun | None:
        row = self._connection.execute(
            select(extraction_runs).where(
                extraction_runs.c.parse_run_id == parse_run_id,
                extraction_runs.c.config_hash == config_hash,
                extraction_runs.c.status == RunStatus.SUCCEEDED.value,
            )
        ).one_or_none()
        return to_model(ExtractionRun, row) if row else None

    def finish_run(self, run: ExtractionRun) -> None:
        self._connection.execute(
            update(extraction_runs)
            .where(
                extraction_runs.c.id == run.id,
                extraction_runs.c.status == RunStatus.RUNNING.value,
            )
            .values(
                status=run.status.value,
                token_usage=dict(run.token_usage) if run.token_usage is not None else None,
                cost_estimate_usd=run.cost_estimate_usd,
                error=dict(run.error) if run.error is not None else None,
                report=dict(run.report) if run.report is not None else None,
                output_storage_key=run.output_storage_key,
                finished_at=run.finished_at,
            )
        )

    def list_runs(self, workspace_id: UUID, paper_version_id: UUID) -> list[ExtractionRun]:
        rows = self._connection.execute(
            select(extraction_runs)
            .join(parse_runs, parse_runs.c.id == extraction_runs.c.parse_run_id)
            .where(
                extraction_runs.c.workspace_id == workspace_id,
                parse_runs.c.paper_version_id == paper_version_id,
            )
            .order_by(extraction_runs.c.id.desc())
        )
        return [to_model(ExtractionRun, row) for row in rows]

    # ------------------------------------------------------------------ registries
    def register_prompt(self, name: str, version: str, template: str, content_hash: str) -> None:
        self._register(
            prompt_registry,
            "uq_prompt_registry_name_version",
            name=name,
            version=version,
            template=template,
            content_hash=content_hash,
        )

    def register_schema(
        self, name: str, version: str, json_schema: Mapping[str, Any], content_hash: str
    ) -> None:
        self._register(
            schema_registry,
            "uq_schema_registry_name_version",
            name=name,
            version=version,
            json_schema=dict(json_schema),
            content_hash=content_hash,
        )

    def register_model(
        self, provider: str, model_name: str, model_version: str, purpose: str
    ) -> None:
        self._register(
            model_registry,
            "uq_model_registry_identity",
            provider=provider,
            model_name=model_name,
            model_version=model_version,
            purpose=purpose,
        )

    def _register(self, table: Table, constraint: str, **values: Any) -> None:
        self._connection.execute(
            upsert(table)
            .values(id=new_id(), **values)
            .on_conflict_do_nothing(constraint=constraint)
        )

    # --------------------------------------------------------------------- content
    def add_condition_set(self, condition_set: ConditionSet, items: Sequence[Condition]) -> None:
        self._connection.execute(
            insert(condition_sets).values(to_values(condition_set, condition_sets))
        )
        if items:
            self._connection.execute(
                insert(conditions), [to_values(item, conditions) for item in items]
            )

    def add_research_question(self, question: ResearchQuestion) -> None:
        self._connection.execute(
            insert(research_questions).values(to_values(question, research_questions))
        )

    def add_experiment(self, experiment: Experiment) -> None:
        self._connection.execute(insert(experiments).values(to_values(experiment, experiments)))

    def add_result(self, result: Result) -> None:
        self._connection.execute(insert(results).values(to_values(result, results)))

    def add_links(self, table: str, links: Sequence[EvidenceLink]) -> None:
        if not links:
            return
        target, owner_column = _LINK_TABLES[table]
        rows = []
        for link in links:
            values = to_values(link, target)
            values[owner_column] = link.owner_id
            rows.append(values)
        self._connection.execute(insert(target), rows)

    def set_review_status(self, table: str, item_id: UUID, status: ReviewStatus) -> None:
        target = _REVIEWED_TABLES[table]
        self._connection.execute(
            update(target).where(target.c.id == item_id).values(review_status=status.value)
        )

    def list_research_questions(
        self, workspace_id: UUID, paper_version_id: UUID
    ) -> list[ResearchQuestion]:
        rows = self._connection.execute(
            select(research_questions)
            .where(
                research_questions.c.workspace_id == workspace_id,
                research_questions.c.paper_version_id == paper_version_id,
            )
            .order_by(research_questions.c.id)
        )
        return [to_model(ResearchQuestion, row) for row in rows]

    def list_results(self, workspace_id: UUID, paper_version_id: UUID) -> list[Result]:
        rows = self._connection.execute(
            select(results)
            .where(
                results.c.workspace_id == workspace_id,
                results.c.paper_version_id == paper_version_id,
            )
            .order_by(results.c.id)
        )
        return [to_model(Result, row) for row in rows]

    def list_experiments(self, workspace_id: UUID, paper_version_id: UUID) -> list[Experiment]:
        rows = self._connection.execute(
            select(experiments)
            .where(
                experiments.c.workspace_id == workspace_id,
                experiments.c.paper_version_id == paper_version_id,
            )
            .order_by(experiments.c.id)
        )
        return [to_model(Experiment, row) for row in rows]

    def get_results(self, workspace_id: UUID, result_ids: Collection[UUID]) -> list[Result]:
        if not result_ids:
            return []
        rows = self._connection.execute(
            select(results)
            .where(results.c.workspace_id == workspace_id, results.c.id.in_(list(result_ids)))
            .order_by(results.c.id)
        )
        return [to_model(Result, row) for row in rows]

    def results_of_versions(
        self, workspace_id: UUID, paper_version_ids: Collection[UUID]
    ) -> list[Result]:
        if not paper_version_ids:
            return []
        rows = self._connection.execute(
            select(results)
            .where(
                results.c.workspace_id == workspace_id,
                results.c.paper_version_id.in_(list(paper_version_ids)),
            )
            .order_by(results.c.paper_version_id, results.c.id)
        )
        return [to_model(Result, row) for row in rows]

    def experiments_of_versions(
        self, workspace_id: UUID, paper_version_ids: Collection[UUID]
    ) -> list[Experiment]:
        if not paper_version_ids:
            return []
        rows = self._connection.execute(
            select(experiments)
            .where(
                experiments.c.workspace_id == workspace_id,
                experiments.c.paper_version_id.in_(list(paper_version_ids)),
            )
            .order_by(experiments.c.paper_version_id, experiments.c.id)
        )
        return [to_model(Experiment, row) for row in rows]

    def list_conditions(self, condition_set_ids: Collection[UUID]) -> list[Condition]:
        if not condition_set_ids:
            return []
        rows = self._connection.execute(
            select(conditions)
            .where(conditions.c.condition_set_id.in_(condition_set_ids))
            .order_by(conditions.c.condition_set_id, conditions.c.key)
        )
        return [to_model(Condition, row) for row in rows]

    def list_links(self, table: str, owner_ids: Collection[UUID]) -> list[EvidenceLink]:
        if not owner_ids:
            return []
        target, owner_column = _LINK_TABLES[table]
        rows = self._connection.execute(
            select(target, target.c[owner_column].label("owner_id"))
            .where(target.c[owner_column].in_(owner_ids))
            .order_by(target.c.id)
        )
        return [to_model(EvidenceLink, row) for row in rows]

    # -------------------------------------------------------------------- entities
    def find_entities(self, workspace_id: UUID, entity_type: EntityType, key: str) -> list[Entity]:
        aliased = (
            select(entity_aliases.c.entity_id)
            .where(_sql_key(entity_aliases.c.alias_text) == key)
            .scalar_subquery()
        )
        rows = self._connection.execute(
            select(entities)
            .where(
                entities.c.workspace_id == workspace_id,
                entities.c.entity_type == entity_type.value,
                entities.c.status.in_([EntityStatus.ACTIVE.value, EntityStatus.MERGED.value]),
                or_(_sql_key(entities.c.canonical_name) == key, entities.c.id.in_(aliased)),
            )
            .order_by(entities.c.id)
        )
        # A merged entity's names answer for the entity it was merged into (ontology §3.7).
        found: dict[UUID, Entity] = {}
        for row in rows:
            entity = self._follow_merges(to_model(Entity, row))
            if entity is not None:
                found.setdefault(entity.id, entity)
        return sorted(found.values(), key=lambda entity: entity.id)

    def _follow_merges(self, entity: Entity) -> Entity | None:
        seen: set[UUID] = set()
        while entity.status is EntityStatus.MERGED and entity.merged_into_id is not None:
            if entity.id in seen:
                return None
            seen.add(entity.id)
            row = self._connection.execute(
                select(entities).where(entities.c.id == entity.merged_into_id)
            ).first()
            if row is None:
                return None
            entity = to_model(Entity, row)
        return entity if entity.status is EntityStatus.ACTIVE else None

    def add_entity(self, entity: Entity) -> None:
        self._connection.execute(insert(entities).values(to_values(entity, entities)))

    def add_alias(self, alias: EntityAlias) -> None:
        self._connection.execute(
            upsert(entity_aliases)
            .values(to_values(alias, entity_aliases))
            .on_conflict_do_nothing(constraint="uq_entity_aliases_entity_id_alias_text")
        )

    def add_mention(self, mention: EntityMentionRecord) -> None:
        self._connection.execute(
            upsert(entity_mentions)
            .values(to_values(mention, entity_mentions))
            .on_conflict_do_nothing(constraint="uq_entity_mentions_entity_id_evidence_span_id")
        )

    def get_entities(self, entity_ids: Collection[UUID]) -> dict[UUID, Entity]:
        if not entity_ids:
            return {}
        rows = self._connection.execute(select(entities).where(entities.c.id.in_(entity_ids)))
        return {row.id: to_model(Entity, row) for row in rows}

    def list_entities(
        self,
        workspace_id: UUID,
        *,
        entity_type: EntityType | None,
        query: str | None,
        limit: int,
        offset: int,
    ) -> list[Entity]:
        statement = select(entities).where(
            entities.c.workspace_id == workspace_id,
            entities.c.status == EntityStatus.ACTIVE.value,
        )
        if entity_type is not None:
            statement = statement.where(entities.c.entity_type == entity_type.value)
        if query:
            pattern = "%" + query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            statement = statement.where(entities.c.canonical_name.ilike(pattern + "%"))
        rows = self._connection.execute(
            statement.order_by(func.lower(entities.c.canonical_name), entities.c.id)
            .limit(limit)
            .offset(offset)
        )
        return [to_model(Entity, row) for row in rows]

    def mention_counts(self, entity_ids: Collection[UUID]) -> dict[UUID, int]:
        if not entity_ids:
            return {}
        rows = self._connection.execute(
            select(entity_mentions.c.entity_id, func.count())
            .where(entity_mentions.c.entity_id.in_(entity_ids))
            .group_by(entity_mentions.c.entity_id)
        )
        return {row[0]: int(row[1]) for row in rows}

    def link_claim_entity(self, claim: Claim, entity_id: UUID, role: str) -> None:
        self._connection.execute(
            upsert(claim_entities)
            .values(
                id=new_id(),
                tenant_id=claim.tenant_id,
                workspace_id=claim.workspace_id,
                claim_id=claim.id,
                entity_id=entity_id,
                mention_role=role,
                created_by=claim.created_by,
            )
            .on_conflict_do_nothing(constraint="uq_claim_entities_link")
        )
