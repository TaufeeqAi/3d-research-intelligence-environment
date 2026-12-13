"""The papers and entities a question names, found once per question.

The router, graph retrieval, structured retrieval and GraphRAG local search all start from
the same names, so they are looked up once: papers in scope by title, short name or
identifier, and entities of the workspace by name or alias. Entities are followed through
merges, so a merged entity counts as the one it was merged into.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.application.ports import UnitOfWork
from app.domain.graph.linking import Anchor, find_names
from app.domain.graph.models import final_entity
from app.domain.research.planning import PaperRef, short_name
from app.domain.research.routing import NamedEntity
from app.domain.vocabulary import EntityType, RefType

MAX_ANCHORS = 6


@dataclass(frozen=True, slots=True)
class LinkedEntity:
    anchor: Anchor
    # The entity the name stands for after merges.
    entity_id: UUID
    entity_type: EntityType
    canonical_name: str
    names: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class QuestionLinks:
    papers: tuple[Anchor, ...] = ()
    entities: tuple[LinkedEntity, ...] = ()

    @property
    def anchors(self) -> tuple[Anchor, ...]:
        """Every name found, in the order the question gives them."""
        found = [*self.papers, *(entity.anchor for entity in self.entities)]
        return tuple(sorted(found, key=lambda anchor: anchor.position))

    def of_types(self, *types: EntityType) -> tuple[LinkedEntity, ...]:
        return tuple(entity for entity in self.entities if entity.entity_type in types)

    def named(self) -> tuple[NamedEntity, ...]:
        return tuple(NamedEntity(e.anchor.name, e.entity_type) for e in self.entities)

    def as_json(self) -> list[dict[str, Any]]:
        return [
            {"type": anchor.node_type, "id": str(anchor.canonical_id), "name": anchor.name}
            for anchor in self.anchors
        ]


def link_question(
    uow: UnitOfWork,
    workspace_id: UUID,
    papers: Sequence[PaperRef],
    allowed: frozenset[UUID],
    question: str,
) -> QuestionLinks:
    paper_names = {
        paper.paper_id: [name for name in (paper.title, short_name(paper.title), *paper.identifiers)
                         if name]
        for paper in papers
        if paper.paper_id in allowed
    }  # fmt: skip
    paper_anchors = find_names(question, paper_names, RefType.PAPER.value)
    records = {
        entity.id: (entity, aliases) for entity, aliases in uow.graph.entity_names(workspace_id)
    }
    taken = {anchor.position for anchor in paper_anchors}
    entity_anchors = [
        anchor
        for anchor in find_names(
            question,
            {entity_id: [entity.canonical_name, *aliases] for entity_id, (entity, aliases) in
             records.items()},
            RefType.ENTITY.value,
        )
        if anchor.position not in taken
    ]  # fmt: skip
    kept = sorted([*paper_anchors, *entity_anchors], key=lambda a: a.position)[:MAX_ANCHORS]
    merged = uow.graph.merged_entities(workspace_id) if entity_anchors else {}
    entities: list[LinkedEntity] = []
    for anchor in kept:
        if anchor.node_type != RefType.ENTITY.value:
            continue
        entity, aliases = records[anchor.canonical_id]
        entities.append(
            LinkedEntity(
                anchor=anchor,
                entity_id=final_entity(entity.id, merged),
                entity_type=entity.entity_type,
                canonical_name=entity.canonical_name,
                names=(entity.canonical_name, *aliases),
            )
        )
    return QuestionLinks(
        papers=tuple(a for a in kept if a.node_type == RefType.PAPER.value),
        entities=tuple(entities),
    )
