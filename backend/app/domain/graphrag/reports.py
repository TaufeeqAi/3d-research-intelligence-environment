"""Reports written by code from a community's structure (``extractive-1``).

An extractive report says only what the graph says: which entities the community's papers
share, which papers cite which, and how strongly. Each finding names the relationships,
citations and evidence spans it was read from. A finding without evidence spans is left out,
because it could not lead retrieval anywhere a reader can check.

Nothing here calls a model, so building the index costs nothing and a build can be repeated
exactly. A model reporter (see the application layer) may write better prose, under a budget,
and falls back to this report when it fails or the budget is spent.
"""

import hashlib
from collections import defaultdict
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.graphrag.adapter import CorpusLink, CorpusNode
from app.domain.graphrag.models import (
    EXTRACTIVE_REPORTER,
    CommunityReport,
    Finding,
    NodeKey,
    NodeType,
)
from app.domain.research.planning import short_name
from app.domain.vocabulary import Predicate, ReportKind, StructuralPredicate

MAX_TITLE_NAMES = 3
MAX_LISTED = 4
MAX_FINDING_SPANS = 6

# What a paper does to an entity, said of several papers and of one.
_PREDICATE_WORDS: Mapping[str, tuple[str, str]] = {
    Predicate.PROPOSES.value: ("propose", "proposes"),
    Predicate.INTRODUCES_DATASET.value: ("introduce", "introduces"),
    Predicate.INTRODUCES_METRIC.value: ("introduce", "introduces"),
    Predicate.USES_DATASET.value: ("use", "uses"),
    Predicate.MEASURED_WITH.value: ("measure with", "measures with"),
    Predicate.EVALUATES_ON_TASK.value: ("evaluate on", "evaluates on"),
    Predicate.COMPARES_AGAINST.value: ("compare against", "compares against"),
    Predicate.EXTENDS.value: ("extend", "extends"),
    Predicate.VARIANT_OF.value: ("are variants of", "is a variant of"),
    Predicate.AUTHORED_BY.value: ("are written by", "is written by"),
    Predicate.AFFILIATED_WITH.value: ("are affiliated with", "is affiliated with"),
    Predicate.REPORTS.value: ("report", "reports"),
    Predicate.RELATED_TO.value: ("relate to", "relates to"),
    StructuralPredicate.RESULT_FOR.value: ("report results for", "reports results for"),
    StructuralPredicate.MENTIONS.value: ("mention", "mentions"),
}
_RELATE = ("relate to", "relates to")
_TYPE_HEADINGS: Mapping[str, str] = {
    "method": "Methods",
    "model": "Models",
    "dataset": "Datasets",
    "benchmark": "Benchmarks",
    "metric": "Metrics",
    "task": "Tasks",
    "researcher": "Researchers",
    "institution": "Institutions",
    "software": "Software",
    "hardware": "Hardware",
    "venue": "Venues",
}


@dataclass(frozen=True, slots=True)
class CommunityInput:
    """What a reporter is given about one community."""

    members: tuple[CorpusNode, ...]
    links: tuple[CorpusLink, ...]
    # Each member's total link weight inside the community.
    strength: Mapping[NodeKey, float]

    @property
    def papers(self) -> list[CorpusNode]:
        return self._ranked(NodeType.PAPER)

    @property
    def entities(self) -> list[CorpusNode]:
        return self._ranked(NodeType.ENTITY)

    def _ranked(self, node_type: NodeType) -> list[CorpusNode]:
        return sorted(
            (m for m in self.members if m.key.node_type is node_type),
            key=lambda m: (-self.strength.get(m.key, 0.0), m.label.lower(), str(m.key)),
        )


@dataclass(frozen=True, slots=True)
class ReporterIdentity:
    """Who writes reports: recorded with every build, so a changed prompt or model makes the
    next build differ from the current one."""

    reporter: str
    model: str | None = None
    prompt_name: str | None = None
    prompt_version: str | None = None
    prompt_template: str | None = field(default=None, repr=False)
    settings: Mapping[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "reporter": self.reporter,
            "model": self.model,
            "prompt_name": self.prompt_name,
            "prompt_version": self.prompt_version,
            "prompt_sha256": hashlib.sha256(self.prompt_template.encode()).hexdigest()
            if self.prompt_template
            else None,
            "settings": dict(self.settings),
        }


EXTRACTIVE = ReporterIdentity(EXTRACTIVE_REPORTER)


@dataclass(frozen=True, slots=True)
class ReportOutcome:
    report: CommunityReport
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate_usd: Decimal | None = None


def community_input(members: Iterable[CorpusNode], links: Iterable[CorpusLink]) -> CommunityInput:
    """The members and the links between them, with each member's strength."""
    nodes = tuple(sorted(members, key=lambda m: m.key))
    inside = {node.key for node in nodes}
    kept = tuple(
        sorted(
            (link for link in links if link.a in inside and link.b in inside),
            key=lambda link: link.ends,
        )
    )
    strength: dict[NodeKey, float] = defaultdict(float)
    for link in kept:
        strength[link.a] += link.weight
        strength[link.b] += link.weight
    return CommunityInput(nodes, kept, dict(strength))


def paper_name(node: CorpusNode) -> str:
    return short_name(node.label) or node.label


def _listing(names: Sequence[str]) -> str:
    shown = list(names[:MAX_LISTED])
    rest = len(names) - len(shown)
    if rest > 0:
        return f"{', '.join(shown)} and {rest} more"
    if len(shown) > 1:
        return f"{', '.join(shown[:-1])} and {shown[-1]}"
    return shown[0] if shown else ""


def _spans(links: Sequence[CorpusLink]) -> tuple[UUID, ...]:
    spans: list[UUID] = []
    for link in links:
        for span in link.evidence_span_ids:
            if span not in spans:
                spans.append(span)
            if len(spans) >= MAX_FINDING_SPANS:
                return tuple(spans)
    return tuple(spans)


def _finding(text: str, links: Sequence[CorpusLink]) -> Finding:
    return Finding(
        text=text,
        relationship_ids=tuple(sorted({r for link in links for r in link.relationship_ids})),
        citation_ids=tuple(sorted({c for link in links for c in link.citation_ids})),
        evidence_span_ids=_spans(links),
        paper_ids=tuple(sorted({p for link in links for p in link.paper_ids})),
    )


def _entity_findings(community: CommunityInput) -> list[tuple[float, Finding]]:
    labels = {member.key: member for member in community.members}
    found: list[tuple[float, Finding]] = []
    for entity in community.entities:
        links = sorted(
            (link for link in community.links if entity.key in link.ends
             and link.other(entity.key).node_type is NodeType.PAPER),
            key=lambda link: (-link.weight, str(link.other(entity.key))),
        )  # fmt: skip
        if not links:
            continue
        papers = [paper_name(labels[link.other(entity.key)]) for link in links]
        form = 0 if len(papers) > 1 else 1
        words = sorted(
            {_PREDICATE_WORDS.get(p, _RELATE)[form] for link in links for p in link.predicates}
        )
        kind = entity.entity_type or "entity"
        subject = "1 paper" if len(papers) == 1 else f"{len(papers)} papers"
        text = (
            f"{subject} in this community {' or '.join(words)} the {kind} {entity.label}: "
            f"{_listing(papers)}."
        )
        finding = _finding(text, links)
        if finding.evidence_span_ids:
            found.append((sum(link.weight for link in links), finding))
    return found


def _citation_findings(community: CommunityInput) -> list[tuple[float, Finding]]:
    labels = {member.key: member for member in community.members}
    cited: dict[NodeKey, list[CorpusLink]] = defaultdict(list)
    for link in community.links:
        if Predicate.CITES.value in link.predicates:
            # A link between two papers keeps the citing paper's id; the other end is cited.
            for end in link.ends:
                if end.canonical_id not in link.paper_ids:
                    cited[end].append(link)
    found: list[tuple[float, Finding]] = []
    for key, links in sorted(cited.items(), key=lambda item: (-len(item[1]), str(item[0]))):
        citing = sorted(paper_name(labels[link.other(key)]) for link in links)
        subject = "1 paper" if len(citing) == 1 else f"{len(citing)} papers"
        text = f"{paper_name(labels[key])} is cited by {subject} in this community: " + (
            f"{_listing(citing)}."
        )
        finding = _finding(text, links)
        if finding.evidence_span_ids:
            found.append((sum(link.weight for link in links), finding))
    return found


def _title(community: CommunityInput) -> str:
    names = [entity.label for entity in community.entities[:MAX_TITLE_NAMES]]
    if not names:
        names = [paper_name(paper) for paper in community.papers[:MAX_TITLE_NAMES]]
    return ", ".join(names) or "Unnamed community"


def _summary(community: CommunityInput) -> str:
    papers, entities = community.papers, community.entities
    sentences = [
        f"{len(papers)} paper{'s' if len(papers) != 1 else ''} and "
        f"{len(entities)} entit{'ies' if len(entities) != 1 else 'y'}."
    ]
    by_type: dict[str, list[str]] = defaultdict(list)
    for entity in entities:
        by_type[entity.entity_type or "other"].append(entity.label)
    for kind, heading in _TYPE_HEADINGS.items():
        if by_type.get(kind):
            sentences.append(f"{heading}: {_listing(by_type[kind])}.")
    if papers:
        sentences.append(f"Most connected papers: {_listing([paper_name(p) for p in papers])}.")
    return " ".join(sentences)


def extractive_report(community: CommunityInput, *, max_findings: int) -> CommunityReport:
    findings = sorted(
        _entity_findings(community) + _citation_findings(community),
        key=lambda item: (-item[0], item[1].text),
    )
    return CommunityReport(
        title=_title(community),
        summary=_summary(community),
        findings=tuple(finding for _, finding in findings[:max_findings]),
        kind=ReportKind.EXTRACTIVE,
    )
