"""GraphRAG retrieval: evidence reached through communities (local and global search).

Local search starts from the entities and papers a question names, finds for each the most
specific community that holds it together with another paper, and returns the evidence spans
of those communities' findings, the findings about the named things first. A community of one
paper only restates what text search finds in that paper, so it is used only when the named
thing is in no larger one.

Global search is for questions about the papers as a whole. It ranks every community by how
well its report matches the question (BM25, see ``app.domain.graphrag.ranking``) and takes
the best ones that are not nested in each other. When no report shares a word with the
question ("What are the main themes?"), the broadest communities stand for the corpus. The
evidence of the chosen communities is taken in turns, one finding of each at a time, so that
every community contributes.

Both return evidence spans, never report text. The retrieval service maps the spans to
passages of the papers and fuses them with the text ranking; an answer cites those passages
after the usual checks. Reports only decide where to look.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.application.ports import UnitOfWork
from app.application.retrieval.linking import QuestionLinks
from app.domain.graphrag.models import Community, Finding, GraphRagIndex, NodeKey, NodeType
from app.domain.graphrag.ranking import rank
from app.domain.research.routing import RetrievalPath

LOCAL_COMMUNITIES = 3
GLOBAL_COMMUNITIES = 5
MAX_SPANS = 40


@dataclass(frozen=True, slots=True)
class Consulted:
    community: Community
    # Global search: how well the report matched. Local search: the names it holds.
    score: float | None = None
    anchors: tuple[str, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {
            "id": str(self.community.id),
            "title": self.community.title,
            "level": self.community.level,
            "score": round(self.score, 4) if self.score is not None else None,
            "anchors": list(self.anchors),
        }


@dataclass(frozen=True, slots=True)
class CommunityLeads:
    path: RetrievalPath
    index: GraphRagIndex | None = None
    stale: bool = False
    consulted: tuple[Consulted, ...] = ()
    # Evidence spans in the order they should be ranked.
    spans: tuple[UUID, ...] = ()
    notes: Mapping[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "path": self.path.value,
            "index_id": str(self.index.id) if self.index else None,
            "index_version": self.index.version if self.index else None,
            "stale": self.stale,
            "communities": [item.as_json() for item in self.consulted],
            "spans": len(self.spans),
            **self.notes,
        }


def report_text(community: Community) -> str:
    return " ".join(
        [community.title, community.summary, *(finding.text for finding in community.findings)]
    )


def current_build(uow: UnitOfWork, workspace_id: UUID) -> tuple[GraphRagIndex | None, bool]:
    """The build that searches use, and whether the graph changed after it was built."""
    index = uow.graphrag.current_index(workspace_id)
    if index is None:
        return None, False
    projection = uow.graph.projection(workspace_id)
    stale = index.stale_since is not None or (
        projection is not None and index.projection_version_id != projection.id
    )
    return index, stale


def _in_turns(
    communities: Sequence[Community],
    allowed: frozenset[UUID],
    limit: int,
    first: Callable[[Finding], bool] | None = None,
) -> tuple[UUID, ...]:
    """Evidence spans of the communities' findings, one finding of each community per turn."""
    queues: list[list[Finding]] = []
    for community in communities:
        findings = [f for f in community.findings if allowed.intersection(f.paper_ids)]
        if first is not None:
            findings.sort(key=lambda finding: not first(finding))
        queues.append(findings)
    spans: list[UUID] = []
    seen: set[UUID] = set()
    turn = 0
    while len(spans) < limit and any(turn < len(queue) for queue in queues):
        for queue in queues:
            if turn >= len(queue):
                continue
            for span in queue[turn].evidence_span_ids:
                if span not in seen and len(spans) < limit:
                    seen.add(span)
                    spans.append(span)
        turn += 1
    return tuple(spans)


def _specific(community: Community) -> tuple[bool, int, int]:
    return (community.paper_count > 1, community.level, -community.ordinal)


def local_leads(
    uow: UnitOfWork,
    workspace_id: UUID,
    links: QuestionLinks,
    allowed: frozenset[UUID],
    *,
    max_communities: int = LOCAL_COMMUNITIES,
    max_spans: int = MAX_SPANS,
) -> CommunityLeads:
    path = RetrievalPath.GRAPHRAG_LOCAL
    index, stale = current_build(uow, workspace_id)
    if index is None:
        return CommunityLeads(path, notes={"skipped": "no_index"})
    names: dict[NodeKey, str] = {
        NodeKey(NodeType.ENTITY, entity.entity_id): entity.anchor.name for entity in links.entities
    }
    names.update({NodeKey(NodeType.PAPER, a.canonical_id): a.name for a in links.papers})
    if not names:
        return CommunityLeads(path, index, stale, notes={"skipped": "no_names"})
    holding = uow.graphrag.communities_holding(index.id, names)
    communities = uow.graphrag.communities_by_id(workspace_id, holding)
    # The most specific community of each name that reaches beyond one paper: then the
    # deepest level, then the largest.
    deepest: dict[NodeKey, Community] = {}
    for community_id, keys in holding.items():
        community = communities[community_id]
        for key in keys:
            known = deepest.get(key)
            if known is None or _specific(community) > _specific(known):
                deepest[key] = community
    held: dict[UUID, list[str]] = {}
    for key, community in deepest.items():
        held.setdefault(community.id, []).append(names[key])
    chosen = sorted(
        (communities[community_id] for community_id in held),
        key=lambda c: (-len(held[c.id]), -c.level, c.ordinal, str(c.id)),
    )
    chosen = [c for c in chosen if allowed.intersection(c.paper_ids)][:max_communities]
    if not chosen:
        return CommunityLeads(path, index, stale, notes={"skipped": "no_community_in_scope"})
    lowered = [name.lower() for name in names.values()]
    spans = _in_turns(
        chosen,
        allowed,
        max_spans,
        first=lambda finding: any(name in finding.text.lower() for name in lowered),
    )
    consulted = tuple(Consulted(c, anchors=tuple(sorted(held[c.id]))) for c in chosen)
    return CommunityLeads(path, index, stale, consulted, spans)


def _ancestors(community: Community, by_id: Mapping[UUID, Community]) -> set[UUID]:
    found: set[UUID] = set()
    parent = community.parent_id
    while parent is not None and parent not in found:
        found.add(parent)
        parent = by_id[parent].parent_id if parent in by_id else None
    return found


def global_leads(
    uow: UnitOfWork,
    workspace_id: UUID,
    question: str,
    allowed: frozenset[UUID],
    *,
    max_communities: int = GLOBAL_COMMUNITIES,
    max_spans: int = MAX_SPANS,
) -> CommunityLeads:
    path = RetrievalPath.GRAPHRAG_GLOBAL
    index, stale = current_build(uow, workspace_id)
    if index is None:
        return CommunityLeads(path, notes={"skipped": "no_index"})
    every = uow.graphrag.all_communities(index.id)
    by_id = {community.id: community for community in every}
    in_scope = [c for c in every if allowed.intersection(c.paper_ids)]
    if not in_scope:
        return CommunityLeads(path, index, stale, notes={"skipped": "no_community_in_scope"})
    ranked = rank(
        question,
        {c.id: report_text(c) for c in in_scope},
        ordering={c.id: f"{c.level:04d}:{c.ordinal:08d}" for c in in_scope},
    )
    selection = "report_match"
    if not ranked:
        selection = "broadest"
        broadest = min(c.level for c in in_scope)
        ranked = [(c.id, 0.0) for c in in_scope if c.level == broadest]
    chosen: list[tuple[Community, float]] = []
    lineage: set[UUID] = set()
    for community_id, score in ranked:
        community = by_id[community_id]
        family = _ancestors(community, by_id) | {community.id}
        # A community nested in one already chosen, or holding one, covers the same ground.
        if community.id in lineage or family & {c.id for c, _ in chosen}:
            continue
        chosen.append((community, score))
        lineage |= family
        if len(chosen) >= max_communities:
            break
    spans = _in_turns([community for community, _ in chosen], allowed, max_spans)
    consulted = tuple(
        Consulted(community, score if selection == "report_match" else None)
        for community, score in chosen
    )
    return CommunityLeads(path, index, stale, consulted, spans, {"selection": selection})
