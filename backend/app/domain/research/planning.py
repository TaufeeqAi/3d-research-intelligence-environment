"""Deciding how to retrieve for a question: which papers it is about, which parts it has, and
which retrieval mode fits (workflow B: intent, decomposition, retrieval planning).

The plan is made by rules over the question and the titles of the papers in scope. It never
sees document content, so nothing in a paper can steer it.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.retrieval.models import RetrievalMode

RULE_PLANNER = "rules-2"
MAX_SUBQUERIES = 6


class Intent(StrEnum):
    SINGLE_PAPER = "single_paper"
    CROSS_PAPER = "cross_paper"
    COMPARISON = "comparison"
    CORPUS = "corpus"


@dataclass(frozen=True, slots=True)
class PaperRef:
    paper_id: UUID
    title: str
    identifiers: tuple[str, ...] = ()
    retraction_status: str = "none"


@dataclass(frozen=True, slots=True)
class SubQuery:
    text: str
    # Papers this part of the question is restricted to; None searches the whole scope.
    paper_ids: frozenset[UUID] | None = None


@dataclass(frozen=True, slots=True)
class QueryPlan:
    intent: Intent
    mode: RetrievalMode
    queries: tuple[SubQuery, ...]
    mentioned_papers: tuple[UUID, ...]
    planner: str

    def as_json(self) -> dict[str, Any]:
        return {
            "planner": self.planner,
            "intent": self.intent.value,
            "mode": self.mode.value,
            "mentioned_papers": [str(paper) for paper in self.mentioned_papers],
            "queries": [
                {
                    "text": query.text,
                    "paper_ids": sorted(str(p) for p in query.paper_ids)
                    if query.paper_ids is not None
                    else None,
                }
                for query in self.queries
            ],
        }


_COMPARISON = re.compile(
    r"\b(compar\w*|versus|vs\.?|differ\w*|better than|worse than|outperform\w*|"
    r"which (?:method|model|paper|approach)s?)\b",
    re.IGNORECASE,
)
_QUOTED = re.compile(r"[\"“]([^\"”]{2,})[\"”]")
_PART_BREAK = re.compile(
    r"\?\s+|;\s+|,?\s+and\s+(?=(?:how|what|which|why|does|do|is|are|when|where|on which)\b)",
    re.IGNORECASE,
)
_TITLE_BREAK = re.compile(r"\s*[:\u2013\u2014]\s+|\s+-\s+")
# A named paper used as a landmark: the question asks about the papers around it, so it is
# not searched within that paper alone.
NEIGHBOURHOOD_CUE = re.compile(
    r"\b(related to|similar to|(?:papers|works|methods|approaches) like|"
    r"in the same (?:area|line of work|community) as|close to)\b",
    re.IGNORECASE,
)


def short_name(title: str) -> str | None:
    """The name a paper gives its method in the title: ``WorldSim`` in ``WorldSim: Latent
    Video World Models``. None when the title has no such part."""
    full = title.strip()
    head = _TITLE_BREAK.split(full, maxsplit=1)[0]
    return head if head != full and len(head) >= 3 and len(head.split()) <= 4 else None


def _names(paper: PaperRef) -> list[str]:
    """What a question may call the paper: its title, or the name before the title's colon."""
    short = short_name(paper.title)
    return [paper.title.strip(), short] if short else [paper.title.strip()]


def _mentions(question: str, paper: PaperRef) -> bool:
    for name in _names(paper):
        if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", question, re.IGNORECASE):
            return True
    lowered = question.lower()
    return any(len(value) >= 6 and value.lower() in lowered for value in paper.identifiers)


def _parts(question: str) -> list[str]:
    parts = [part.strip(" ?.;") for part in _PART_BREAK.split(question)]
    kept = [part for part in parts if len(part.split()) >= 3]
    return kept if len(kept) > 1 else [question.strip()]


@dataclass(frozen=True, slots=True)
class RuleBasedPlanner:
    @property
    def name(self) -> str:
        return RULE_PLANNER

    def plan(
        self, question: str, papers: Sequence[PaperRef], default_mode: RetrievalMode
    ) -> QueryPlan:
        mentioned = [paper.paper_id for paper in papers if _mentions(question, paper)]
        comparison = bool(_COMPARISON.search(question))
        # A quoted phrase asks for those exact words, which is what keyword search is for.
        mode = RetrievalMode.KEYWORD if _QUOTED.search(question) else default_mode
        parts = _parts(question)

        landmark = len(mentioned) == 1 and NEIGHBOURHOOD_CUE.search(question) is not None
        if len(mentioned) == 1 and not landmark:
            scope = frozenset(mentioned)
            queries = [SubQuery(part, scope) for part in parts]
            intent = Intent.SINGLE_PAPER
        elif len(mentioned) > 1:
            # One search per named paper, so a paper with fewer matching passages still
            # contributes its best ones, and one over all of them together.
            queries = [SubQuery(question.strip(), frozenset({paper})) for paper in mentioned]
            queries.append(SubQuery(question.strip(), frozenset(mentioned)))
            intent = Intent.COMPARISON if comparison else Intent.CROSS_PAPER
        else:
            queries = [SubQuery(part) for part in parts]
            intent = Intent.COMPARISON if comparison else Intent.CORPUS
        return QueryPlan(
            intent=intent,
            mode=mode,
            queries=tuple(queries[:MAX_SUBQUERIES]),
            mentioned_papers=tuple(mentioned),
            planner=self.name,
        )
