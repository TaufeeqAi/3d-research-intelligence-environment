"""Rules that read relationships off one paper version's canonical records (``relations-1``).

The rules are deterministic and use only what extraction already stored and verified. Each
relationship they produce names its basis honestly:

* ``evidence`` when a span shows the relation itself (the table cell of a result under its
  metric column, the sentence in which a paper introduces a method, an author on the title
  page). The evidence links keep the verification status of the item they come from.
* ``inference`` when the relation is a conclusion drawn from records (an experiment's dataset
  condition naming a dataset entity, an author listed only in the document metadata). The rule
  and its inputs are recorded, as invariant I4 requires.

A relationship is accepted (``machine_verified``) only when it restates an item that is itself
accepted, through a link that passed the support check: a result's ``REPORTS``, and the metric
of an accepted result. Everything else waits for a person, like the items it was read from.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.domain.extraction.verification import name_key
from app.domain.vocabulary import (
    EntityType,
    EvidenceRole,
    Predicate,
    RefType,
    RelationshipBasis,
    ReviewStatus,
    VerificationStatus,
    VerifierKind,
)

RULES_VERSION = "relations-1"

_INTRODUCES: Mapping[EntityType, Predicate] = {
    EntityType.METHOD: Predicate.PROPOSES,
    EntityType.MODEL: Predicate.PROPOSES,
    EntityType.DATASET: Predicate.INTRODUCES_DATASET,
    EntityType.BENCHMARK: Predicate.INTRODUCES_DATASET,
    EntityType.METRIC: Predicate.INTRODUCES_METRIC,
}
_DATASET_TYPES = frozenset({EntityType.DATASET, EntityType.BENCHMARK})
_COMPARED_TYPES = frozenset({EntityType.METHOD, EntityType.MODEL})
MAX_EVIDENCE = 10


# ----------------------------------------------------------------------------- inputs
@dataclass(frozen=True, slots=True)
class EntityFact:
    id: UUID
    entity_type: EntityType
    name: str
    aliases: tuple[str, ...] = ()

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(k for k in (name_key(n) for n in (self.name, *self.aliases)) if k)


@dataclass(frozen=True, slots=True)
class LinkFact:
    """An evidence link of the item a relationship restates, with who verified it."""

    span_id: UUID
    status: VerificationStatus
    verifier_kind: VerifierKind | None = None
    verifier_id: str | None = None
    verifier_version: str | None = None


@dataclass(frozen=True, slots=True)
class ResultFact:
    id: UUID
    experiment_id: UUID
    subject_entity_id: UUID | None
    metric_entity_id: UUID
    review_status: ReviewStatus
    links: tuple[LinkFact, ...]


@dataclass(frozen=True, slots=True)
class ExperimentFact:
    id: UUID
    label: str
    dataset_condition_id: UUID | None = None
    dataset_text: str | None = None


@dataclass(frozen=True, slots=True)
class AuthorFact:
    paper_author_id: UUID
    researcher_entity_id: UUID
    name: str
    span_id: UUID | None


@dataclass(frozen=True, slots=True)
class VersionFacts:
    """Everything the rules read about one paper version."""

    paper_id: UUID
    paper_version_id: UUID
    entities: Mapping[UUID, EntityFact]
    # Spans where each entity is mentioned in this version, in document order.
    mentions: Mapping[UUID, tuple[UUID, ...]]
    # Entities this paper introduces, with the span of the sentence that says so.
    introduced: Mapping[UUID, UUID]
    experiments: Sequence[ExperimentFact]
    results: Sequence[ResultFact]
    authors: Sequence[AuthorFact] = ()


# ---------------------------------------------------------------------------- output
@dataclass(frozen=True, slots=True)
class EvidenceDraft:
    span_id: UUID
    role: EvidenceRole
    status: VerificationStatus
    # A span found by code (a mention, an author's name) was checked by the quote locator.
    verifier_kind: VerifierKind | None = VerifierKind.CODE
    verifier_id: str | None = "quote-locator"
    verifier_version: str | None = RULES_VERSION


@dataclass(frozen=True, slots=True)
class RelationshipDraft:
    rule: str
    predicate: Predicate
    subject_type: RefType
    subject_id: UUID
    object_type: RefType
    object_id: UUID
    basis: RelationshipBasis
    evidence: tuple[EvidenceDraft, ...] = ()
    inference_rule: str | None = None
    inference_inputs: Mapping[str, Any] | None = None
    accepted: bool = False
    qualifiers: Mapping[str, Any] = field(default_factory=dict)

    @property
    def derivation(self) -> str:
        return f"{RULES_VERSION}/{self.rule}"


def derive(facts: VersionFacts) -> list[RelationshipDraft]:
    """The relationships of one paper version, in a stable order."""
    drafts = [
        *_reports(facts),
        *_measured_with(facts),
        *_compares_against(facts),
        *_uses_dataset(facts),
        *_introduces(facts),
        *_authored_by(facts),
    ]
    return drafts


def _support(links: Sequence[LinkFact]) -> tuple[EvidenceDraft, ...]:
    seen: dict[UUID, EvidenceDraft] = {}
    for link in links:
        if link.status is VerificationStatus.FAILED or link.span_id in seen:
            continue
        seen[link.span_id] = EvidenceDraft(
            link.span_id, EvidenceRole.SUPPORT, link.status,
            link.verifier_kind, link.verifier_id, link.verifier_version,
        )  # fmt: skip
    return tuple(seen.values())[:MAX_EVIDENCE]


def _accepted(result: ResultFact) -> bool:
    return result.review_status.is_accepted and any(
        link.status.counts_for_acceptance for link in result.links
    )


def _reports(facts: VersionFacts) -> list[RelationshipDraft]:
    drafts: list[RelationshipDraft] = []
    for result in facts.results:
        evidence = _support(result.links)
        if evidence:
            drafts.append(
                RelationshipDraft(
                    rule="reports", predicate=Predicate.REPORTS,
                    subject_type=RefType.PAPER_VERSION, subject_id=facts.paper_version_id,
                    object_type=RefType.RESULT, object_id=result.id,
                    basis=RelationshipBasis.EVIDENCE, evidence=evidence,
                    accepted=_accepted(result),
                )
            )  # fmt: skip
    return drafts


def _by_experiment(facts: VersionFacts) -> dict[UUID, list[ResultFact]]:
    grouped: dict[UUID, list[ResultFact]] = defaultdict(list)
    for result in facts.results:
        grouped[result.experiment_id].append(result)
    return grouped


def _measured_with(facts: VersionFacts) -> list[RelationshipDraft]:
    drafts: list[RelationshipDraft] = []
    grouped = _by_experiment(facts)
    for experiment in facts.experiments:
        metrics: dict[UUID, list[ResultFact]] = defaultdict(list)
        for result in grouped.get(experiment.id, []):
            metrics[result.metric_entity_id].append(result)
        for metric_id, results in metrics.items():
            evidence = _support([link for r in results for link in r.links])
            if not evidence:
                continue
            # The cell sits under the metric's column: an accepted result shows the relation.
            drafts.append(
                RelationshipDraft(
                    rule="measured_with", predicate=Predicate.MEASURED_WITH,
                    subject_type=RefType.EXPERIMENT, subject_id=experiment.id,
                    object_type=RefType.ENTITY, object_id=metric_id,
                    basis=RelationshipBasis.EVIDENCE, evidence=evidence,
                    accepted=any(_accepted(r) for r in results),
                    qualifiers={"result_ids": sorted(str(r.id) for r in results)},
                )
            )  # fmt: skip
    return drafts


def _compares_against(facts: VersionFacts) -> list[RelationshipDraft]:
    """Methods measured in an experiment beside one the paper introduces are its baselines."""
    drafts: list[RelationshipDraft] = []
    grouped = _by_experiment(facts)
    for experiment in facts.experiments:
        subjects: dict[UUID, list[ResultFact]] = defaultdict(list)
        for result in grouped.get(experiment.id, []):
            if result.subject_entity_id is not None:
                subjects[result.subject_entity_id].append(result)
        own = {s for s in subjects if s in facts.introduced}
        if not own:
            continue
        for subject_id, results in subjects.items():
            entity = facts.entities.get(subject_id)
            if subject_id in own or entity is None or entity.entity_type not in _COMPARED_TYPES:
                continue
            evidence = _support([link for r in results for link in r.links])
            if evidence:
                drafts.append(
                    RelationshipDraft(
                        rule="compares_against", predicate=Predicate.COMPARES_AGAINST,
                        subject_type=RefType.EXPERIMENT, subject_id=experiment.id,
                        object_type=RefType.ENTITY, object_id=subject_id,
                        basis=RelationshipBasis.EVIDENCE, evidence=evidence,
                        qualifiers={"compared_with": sorted(str(o) for o in own)},
                    )
                )  # fmt: skip
    return drafts


def _uses_dataset(facts: VersionFacts) -> list[RelationshipDraft]:
    drafts: list[RelationshipDraft] = []
    datasets = [e for e in facts.entities.values() if e.entity_type in _DATASET_TYPES]
    for experiment in facts.experiments:
        if not experiment.dataset_text or experiment.dataset_condition_id is None:
            continue
        key = name_key(experiment.dataset_text)
        matches = [e for e in datasets if key and key in e.keys]
        if len(matches) != 1:
            continue
        dataset = matches[0]
        context = tuple(
            EvidenceDraft(span, EvidenceRole.CONTEXT, VerificationStatus.LOCATOR_VERIFIED)
            for span in facts.mentions.get(dataset.id, ())[:3]
        )
        drafts.append(
            RelationshipDraft(
                rule="uses_dataset", predicate=Predicate.USES_DATASET,
                subject_type=RefType.EXPERIMENT, subject_id=experiment.id,
                object_type=RefType.ENTITY, object_id=dataset.id,
                basis=RelationshipBasis.INFERENCE, evidence=context,
                inference_rule=f"{RULES_VERSION}/uses_dataset: the experiment's dataset "
                "condition names this dataset entity",
                inference_inputs={
                    "experiment_id": str(experiment.id),
                    "condition_id": str(experiment.dataset_condition_id),
                    "condition_value": experiment.dataset_text,
                    "entity_id": str(dataset.id),
                },
            )
        )  # fmt: skip
    return drafts


def _introduces(facts: VersionFacts) -> list[RelationshipDraft]:
    drafts: list[RelationshipDraft] = []
    for entity_id, span_id in facts.introduced.items():
        entity = facts.entities.get(entity_id)
        predicate = _INTRODUCES.get(entity.entity_type) if entity else None
        if predicate is None:
            continue
        drafts.append(
            RelationshipDraft(
                rule="introduces", predicate=predicate,
                subject_type=RefType.PAPER, subject_id=facts.paper_id,
                object_type=RefType.ENTITY, object_id=entity_id,
                basis=RelationshipBasis.EVIDENCE,
                evidence=(EvidenceDraft(span_id, EvidenceRole.SUPPORT,
                                        VerificationStatus.LOCATOR_VERIFIED),),
            )
        )  # fmt: skip
    return drafts


def _authored_by(facts: VersionFacts) -> list[RelationshipDraft]:
    drafts: list[RelationshipDraft] = []
    for author in facts.authors:
        if author.span_id is not None:
            drafts.append(
                RelationshipDraft(
                    rule="authored_by", predicate=Predicate.AUTHORED_BY,
                    subject_type=RefType.PAPER, subject_id=facts.paper_id,
                    object_type=RefType.ENTITY, object_id=author.researcher_entity_id,
                    basis=RelationshipBasis.EVIDENCE,
                    evidence=(EvidenceDraft(author.span_id, EvidenceRole.SUPPORT,
                                            VerificationStatus.LOCATOR_VERIFIED),),
                )
            )  # fmt: skip
        else:
            drafts.append(
                RelationshipDraft(
                    rule="authored_by", predicate=Predicate.AUTHORED_BY,
                    subject_type=RefType.PAPER, subject_id=facts.paper_id,
                    object_type=RefType.ENTITY, object_id=author.researcher_entity_id,
                    basis=RelationshipBasis.INFERENCE,
                    inference_rule=f"{RULES_VERSION}/authored_by: listed as an author in the "
                    "document metadata, not found on the first page",
                    inference_inputs={"paper_author_id": str(author.paper_author_id),
                                      "name": author.name},
                )
            )  # fmt: skip
    return drafts
