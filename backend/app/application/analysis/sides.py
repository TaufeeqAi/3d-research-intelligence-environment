"""The claims and results of a project, loaded as the sides of a conflict assessment.

A project's results are those of the latest version of each selected paper, neither rejected
nor superseded (the same rows as the results table). Its claims are those asserted in the
project and those of the same paper versions. Entities are followed through merges, so a
method merged into another counts as that one.
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.application.extraction.service import ResultRecord, result_records
from app.application.ports import UnitOfWork
from app.domain.analysis.conflicts import ClaimSide, NamedEntity, ResultSide, SideCondition
from app.domain.analysis.models import SideRef
from app.domain.claims.models import Claim
from app.domain.common.errors import NotFoundError
from app.domain.extraction.models import Condition, Entity
from app.domain.graph.linking import find_names
from app.domain.graph.models import final_entity
from app.domain.library.models import Paper, PaperVersion
from app.domain.vocabulary import (
    ConflictSideType,
    EntityType,
    EvidenceRole,
    RefType,
    ReviewStatus,
)

# Entities a claim may be about; datasets are found too, so a reader sees the setting.
CLAIM_ENTITY_TYPES = frozenset(
    {EntityType.METHOD, EntityType.MODEL, EntityType.TASK, EntityType.DATASET}
)


@dataclass(frozen=True, slots=True)
class ProjectScope:
    """The papers of a project and the version of each that is read."""

    papers: dict[UUID, Paper]
    versions: dict[UUID, PaperVersion]  # by paper id

    @property
    def version_ids(self) -> list[UUID]:
        return [version.id for version in self.versions.values()]

    def paper_of(self, version_id: UUID) -> Paper | None:
        for paper_id, version in self.versions.items():
            if version.id == version_id:
                return self.papers[paper_id]
        return None


def project_scope(uow: UnitOfWork, workspace_id: UUID, project_id: UUID) -> ProjectScope:
    if uow.identity.get_project(workspace_id, project_id) is None:
        raise NotFoundError("project", project_id)
    papers = {paper.id: paper for paper in uow.identity.list_project_papers(project_id)}
    return ProjectScope(papers, uow.library.latest_versions(workspace_id, list(papers)))


def _condition(condition: Condition) -> SideCondition:
    return SideCondition(
        key=condition.key,
        value_text=condition.value_text,
        unit=condition.unit,
        value_source=condition.value_source,
        evidence_span_id=condition.evidence_span_id,
    )


def _result_side(
    record: ResultRecord,
    paper: Paper,
    version: PaperVersion,
    merged: dict[UUID, UUID],
    finals: dict[UUID, Entity],
) -> ResultSide:
    result = record.result
    metric_id = final_entity(result.metric_entity_id, merged)
    subject_id = (
        final_entity(result.subject_entity_id, merged) if result.subject_entity_id else None
    )
    metric = finals.get(metric_id) or record.metric
    subject = finals.get(subject_id) if subject_id else None
    return ResultSide(
        result_id=result.id,
        paper_id=paper.id,
        paper_title=paper.title,
        paper_version_id=version.id,
        version_label=version.version_label,
        metric_id=metric_id,
        metric_name=metric.canonical_name if metric else "Unnamed metric",
        subject_id=subject_id,
        subject_name=subject.canonical_name if subject else None,
        value_text=result.value_text,
        value_numeric=result.value_numeric,
        unit=result.unit,
        direction=result.direction,
        value_origin=result.value_origin,
        review_status=result.review_status,
        conditions_accepted=record.experiment.review_status.is_accepted,
        conditions=tuple(_condition(c) for c in record.conditions),
        evidence_span_ids=tuple(
            link.evidence_span_id
            for link in record.evidence
            if link.evidence_role is EvidenceRole.SUPPORT
        ),
    )


def result_sides(
    uow: UnitOfWork,
    workspace_id: UUID,
    scope: ProjectScope,
    result_ids: Collection[UUID] | None = None,
) -> list[ResultSide]:
    """The project's current results as sides; only ``result_ids`` when given."""
    by_version = {version.id: paper_id for paper_id, version in scope.versions.items()}
    if result_ids is not None:
        wanted = set(result_ids)
        versions = sorted(
            {
                r.paper_version_id
                for r in uow.extraction.get_results(workspace_id, wanted)
                if r.paper_version_id in by_version
            },
            key=str,
        )
    else:
        wanted = None
        versions = list(by_version)
    records = [
        record
        for record in result_records(uow, workspace_id, versions)
        if record.result.review_status is not ReviewStatus.REJECTED
        and record.result.superseded_by_id is None
        and (wanted is None or record.result.id in wanted)
    ]
    if not records:
        return []
    merged = uow.graph.merged_entities(workspace_id)
    ids = {r.result.metric_entity_id for r in records} | {
        r.result.subject_entity_id for r in records if r.result.subject_entity_id
    }
    finals = uow.extraction.get_entities({final_entity(i, merged) for i in ids})
    sides: list[ResultSide] = []
    for record in records:
        paper_id = by_version[record.result.paper_version_id]
        sides.append(
            _result_side(record, scope.papers[paper_id], scope.versions[paper_id], merged, finals)
        )
    return sides


@dataclass(frozen=True, slots=True)
class _Names:
    names: dict[UUID, list[str]]
    entities: dict[UUID, Entity]
    merged: dict[UUID, UUID]

    def find(self, text: str) -> tuple[NamedEntity, ...]:
        found: dict[UUID, NamedEntity] = {}
        for anchor in find_names(text, self.names, RefType.ENTITY.value):
            entity = self.entities[anchor.canonical_id]
            final = final_entity(entity.id, self.merged)
            target = self.entities.get(final, entity)
            found.setdefault(final, NamedEntity(final, target.canonical_name, target.entity_type))
        return tuple(found.values())


def _names(uow: UnitOfWork, workspace_id: UUID) -> _Names:
    records = uow.graph.entity_names(workspace_id, CLAIM_ENTITY_TYPES)
    return _Names(
        names={entity.id: [entity.canonical_name, *aliases] for entity, aliases in records},
        entities={entity.id: entity for entity, _ in records},
        merged=uow.graph.merged_entities(workspace_id),
    )


def claim_sides(
    uow: UnitOfWork,
    workspace_id: UUID,
    project_id: UUID,
    scope: ProjectScope,
    claim_ids: Collection[UUID] | None = None,
) -> list[ClaimSide]:
    """The project's current claims as sides, with the entities their propositions name."""
    claims = uow.claims.claims_in_scope(
        workspace_id, project_id, scope.version_ids, claim_ids=claim_ids
    )
    if not claims:
        return []
    condition_sets = {c.condition_set_id for c in claims if c.condition_set_id}
    conditions: dict[UUID, list[Condition]] = {}
    for condition in uow.extraction.list_conditions(condition_sets):
        conditions.setdefault(condition.condition_set_id, []).append(condition)
    evidence: dict[UUID, list[UUID]] = {}
    for link in uow.claims.evidence_of_claims([c.id for c in claims]):
        if link.evidence_role is EvidenceRole.SUPPORT:
            evidence.setdefault(link.claim_id, []).append(link.evidence_span_id)
    names = _names(uow, workspace_id)
    return [_claim_side(claim, scope, conditions, evidence, names) for claim in claims]


def _claim_side(
    claim: Claim,
    scope: ProjectScope,
    conditions: dict[UUID, list[Condition]],
    evidence: dict[UUID, list[UUID]],
    names: _Names,
) -> ClaimSide:
    paper = scope.paper_of(claim.paper_version_id) if claim.paper_version_id else None
    version = scope.versions.get(paper.id) if paper else None
    return ClaimSide(
        claim_id=claim.id,
        paper_id=paper.id if paper else None,
        paper_title=paper.title if paper else None,
        paper_version_id=version.id if version else None,
        version_label=version.version_label if version else None,
        claim_type=claim.claim_type,
        proposition=claim.proposition,
        epistemic_status=claim.epistemic_status,
        qualifiers=tuple(claim.qualifiers),
        review_status=claim.review_status,
        entities=names.find(claim.proposition),
        conditions=tuple(_condition(c) for c in conditions.get(claim.condition_set_id, []))
        if claim.condition_set_id
        else (),
        evidence_span_ids=tuple(evidence.get(claim.id, [])),
    )


def load_side(
    uow: UnitOfWork, workspace_id: UUID, project_id: UUID, scope: ProjectScope, ref: SideRef
) -> ResultSide | ClaimSide:
    """One side, which must be a current claim or result of the project."""
    sides: Sequence[ResultSide | ClaimSide]
    if ref.side_type is ConflictSideType.RESULT:
        sides = result_sides(uow, workspace_id, scope, [ref.side_id])
        kind = "result in this project"
    else:
        sides = claim_sides(uow, workspace_id, project_id, scope, [ref.side_id])
        kind = "claim in this project"
    if not sides:
        raise NotFoundError(kind, ref.side_id)
    return sides[0]
