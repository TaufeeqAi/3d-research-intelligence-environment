"""Choosing the retrieval paths for a question (``router-1``).

Text retrieval (hybrid, keyword or dense, as the plan decides) runs for every question. The
other paths are added when a question has the shape each one is for:

* ``structured``: the results the papers report, with their conditions, for comparisons and
  for questions about a metric's values (requirement C3).
* ``graph``: edges of the knowledge graph, for citation questions about a named paper and for
  questions that ask which papers connect to a named entity.
* ``graphrag_local``: the communities around the entities a question names, for questions
  that ask what the papers say about them.
* ``graphrag_global``: community reports, for questions about the corpus as a whole that name
  nothing in it.

A question about one paper's own content never takes a graph or GraphRAG path, so GraphRAG
cannot become mandatory for a simple question. A question that names a paper only to point at
its neighbourhood ("papers related to WorldSim") is not about that paper's content. A path
runs only if the deployment enables it for routing or the caller requires it. What the rules
proposed is recorded either way, so an evaluation can see what routing would have done.

The decision is made by rules over the question, its plan and the names found in it. It never
sees document content, so nothing written in a paper can steer it.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from app.domain.research.planning import NEIGHBOURHOOD_CUE, Intent
from app.domain.vocabulary import EntityType

ROUTER_VERSION = "router-1"
REQUIRED_REASON = "required by the request"


class RetrievalPath(StrEnum):
    TEXT = "text"
    STRUCTURED = "structured"
    GRAPH = "graph"
    GRAPHRAG_LOCAL = "graphrag_local"
    GRAPHRAG_GLOBAL = "graphrag_global"


OPTIONAL_PATHS: tuple[RetrievalPath, ...] = tuple(
    path for path in RetrievalPath if path is not RetrievalPath.TEXT
)
GRAPHRAG_PATHS = frozenset({RetrievalPath.GRAPHRAG_LOCAL, RetrievalPath.GRAPHRAG_GLOBAL})

_SETTING_TYPES = frozenset({EntityType.DATASET, EntityType.BENCHMARK, EntityType.TASK})

_METRIC_CUE = re.compile(
    r"\b(scores?|scored|results?|perform\w*|accuracy|error rates?|best|worst|highest|lowest|"
    r"state[- ]of[- ]the[- ]art|sota|how (?:well|good|accurate))\b",
    re.IGNORECASE,
)
_WHICH_PAPERS = re.compile(
    r"\b(?:which|what|list|name|find|all|any)\s+(?:(?:other|of the|the)\s+)?"
    r"(?:papers?|works?|methods?|models?|approaches|studies|articles?|publications?)\b",
    re.IGNORECASE,
)
_CORPUS_CUE = re.compile(
    r"\b(themes?|trends?|overall|landscape|overview|in general|broadly|"
    r"main (?:approaches|directions|ideas|topics|lines of work|research areas?)|"
    r"research (?:directions?|areas?|topics?)|"
    r"across (?:the |all |these )?(?:papers|corpus|literature|project|collection|works?)|"
    r"(?:the|this) (?:corpus|literature|collection|field)|"
    r"summari[sz]e|summary of|families of|groups? of (?:papers|methods|approaches)|"
    r"clusters? of|kinds of (?:approaches|methods|models))\b",
    re.IGNORECASE,
)
_SYNTHESIS_CUE = re.compile(
    r"\b(how (?:do|does|did|are|is) (?:the |these )?"
    r"(?:papers?|works?|studies|methods?|approaches|authors?)|"
    r"what (?:do|does) (?:the |these )?(?:papers?|works?|studies|literature) "
    r"(?:say|report|find|show)|"
    r"approach(?:es)? to|relat(?:e|es|ed|ionship) (?:to|between)|connections? between|"
    r"role of|in common)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class NamedEntity:
    """An entity of the workspace that the question names, by name or alias."""

    name: str
    entity_type: EntityType


@dataclass(frozen=True, slots=True)
class QuestionSignals:
    """What the router knows about a question besides its words."""

    intent: Intent
    papers_named: int = 0
    entities: tuple[NamedEntity, ...] = ()
    citation_cue: bool = False


def _paths(values: Iterable[RetrievalPath]) -> frozenset[RetrievalPath]:
    return frozenset(path for path in values if path is not RetrievalPath.TEXT)


@dataclass(frozen=True, slots=True)
class PathRequest:
    """Which paths may run besides text.

    ``required`` paths run for every question (a caller asked for them by name, or an
    evaluation configuration fixes them). ``enabled`` paths run when the router proposes them.
    """

    required: frozenset[RetrievalPath] = frozenset()
    enabled: frozenset[RetrievalPath] = frozenset()

    def __post_init__(self) -> None:
        object.__setattr__(self, "required", _paths(self.required))
        object.__setattr__(self, "enabled", _paths(self.enabled))

    @classmethod
    def exactly(cls, paths: Iterable[RetrievalPath]) -> PathRequest:
        return cls(required=frozenset(paths))

    @classmethod
    def routed(
        cls, enabled: Iterable[RetrievalPath], required: Iterable[RetrievalPath] = ()
    ) -> PathRequest:
        return cls(required=frozenset(required), enabled=frozenset(enabled))

    def as_json(self) -> dict[str, Any]:
        return {
            "required": sorted(path.value for path in self.required),
            "enabled": sorted(path.value for path in self.enabled),
        }


@dataclass(frozen=True, slots=True)
class Routing:
    # The paths that run, in a fixed order; text is always first.
    paths: tuple[RetrievalPath, ...]
    # What the rules chose for this question, whether or not those paths are enabled.
    proposed: tuple[RetrievalPath, ...]
    reasons: Mapping[RetrievalPath, str]
    request: PathRequest
    router: str = ROUTER_VERSION

    def uses(self, path: RetrievalPath) -> bool:
        return path in self.paths

    def as_json(self) -> dict[str, Any]:
        return {
            "router": self.router,
            "paths": [path.value for path in self.paths],
            "proposed": [path.value for path in self.proposed],
            "reasons": {path.value: reason for path, reason in self.reasons.items()},
            **self.request.as_json(),
        }


def propose(question: str, signals: QuestionSignals) -> dict[RetrievalPath, str]:
    """The paths the rules choose for a question, each with the reason, text first."""
    reasons: dict[RetrievalPath, str] = {RetrievalPath.TEXT: "every question searches the text"}
    metric = next((e for e in signals.entities if e.entity_type is EntityType.METRIC), None)
    setting = next((e for e in signals.entities if e.entity_type in _SETTING_TYPES), None)
    if metric is not None:
        reasons[RetrievalPath.STRUCTURED] = f"names the metric {metric.name}"
    elif signals.intent is Intent.COMPARISON:
        reasons[RetrievalPath.STRUCTURED] = "asks for a comparison"
    elif _METRIC_CUE.search(question) and (setting is not None or signals.papers_named):
        reasons[RetrievalPath.STRUCTURED] = "asks about reported results"

    # The planner already treats such a question as a corpus question; another planner may not.
    neighbourhood = bool(signals.papers_named) and NEIGHBOURHOOD_CUE.search(question) is not None
    single = signals.intent is Intent.SINGLE_PAPER and not neighbourhood
    if signals.citation_cue and signals.papers_named:
        reasons[RetrievalPath.GRAPH] = "asks about the citations of a named paper"
    elif signals.entities and not single and _WHICH_PAPERS.search(question):
        reasons[RetrievalPath.GRAPH] = f"asks which papers connect to {signals.entities[0].name}"

    if not single:
        corpus = _CORPUS_CUE.search(question) is not None
        if neighbourhood:
            reasons[RetrievalPath.GRAPHRAG_LOCAL] = "asks about the papers around a named paper"
        elif signals.entities and (corpus or _SYNTHESIS_CUE.search(question)):
            names = ", ".join(entity.name for entity in signals.entities[:3])
            reasons[RetrievalPath.GRAPHRAG_LOCAL] = f"asks what the papers say about {names}"
        elif corpus and signals.intent is Intent.CORPUS and not signals.papers_named:
            reasons[RetrievalPath.GRAPHRAG_GLOBAL] = "asks about the papers as a whole"
    return reasons


def route(question: str, signals: QuestionSignals, request: PathRequest) -> Routing:
    """The paths to run: text, the required ones, and the proposed ones that are enabled.

    Every path that runs has a reason: the rule that proposed it, or the request that required
    it. A proposed path that does not run keeps its reason, to show what routing would add.
    """
    proposed = propose(question, signals)
    chosen = {RetrievalPath.TEXT} | request.required | (set(proposed) & request.enabled)
    reasons = dict.fromkeys(request.required, REQUIRED_REASON) | proposed
    return Routing(
        paths=tuple(path for path in RetrievalPath if path in chosen),
        proposed=tuple(path for path in RetrievalPath if path in proposed),
        reasons={path: reasons[path] for path in RetrievalPath if path in reasons},
        request=request,
    )


def parse_paths(text: str) -> frozenset[RetrievalPath]:
    """Paths from a comma-separated setting such as ``"structured,graph"``; text is implied."""
    values = [part.strip().lower() for part in text.split(",") if part.strip()]
    unknown = sorted(set(values) - {path.value for path in RetrievalPath})
    if unknown:
        raise ValueError(f"unknown retrieval paths: {', '.join(unknown)}")
    return _paths(RetrievalPath(value) for value in values)
