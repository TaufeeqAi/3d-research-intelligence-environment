"""Finding the graph nodes a question names, and what it asks about them (``graph-leads-1``).

Graph retrieval starts from anchors: papers the question names by title, short name or
identifier, and entities it names by name or alias. The cues decide which edges to follow
from them. Nothing here calls a model.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.domain.common.text import normalize_text
from app.domain.vocabulary import Predicate, StructuralPredicate

LINKER_VERSION = "graph-leads-1"

_TOKEN = re.compile(r"[0-9a-z]+")
_CITATION_CUE = re.compile(
    r"\b(cit(?:e|es|ed|ing|ation|ations)|build(?:s|ing)?\s+(?:on|upon)|built\s+(?:on|upon)|"
    r"extend(?:s|ed|ing)?|follow(?:s|ed)?[\s-]+up|based\s+on|reference(?:s|d)?)\b",
    re.IGNORECASE,
)
# Common words that are also the names of entities in some lexicons; never anchors alone.
_STOP_NAMES = frozenset({"model", "method", "methods", "models", "data", "dataset", "task"})
MIN_NAME_CHARACTERS = 3


class CitationDirection(StrEnum):
    CITING = "citing"  # papers that cite the anchor
    CITED = "cited"  # papers the anchor cites


# How strongly an edge ties a paper to an entity, for ranking the leads.
PREDICATE_WEIGHTS: Mapping[str, int] = {
    Predicate.PROPOSES.value: 3,
    Predicate.INTRODUCES_DATASET.value: 3,
    Predicate.INTRODUCES_METRIC.value: 3,
    Predicate.USES_DATASET.value: 2,
    Predicate.MEASURED_WITH.value: 2,
    Predicate.COMPARES_AGAINST.value: 2,
    Predicate.AUTHORED_BY.value: 2,
    StructuralPredicate.RESULT_FOR.value: 2,
    StructuralPredicate.MENTIONS.value: 1,
}


@dataclass(frozen=True, slots=True)
class Anchor:
    node_type: str  # "paper" or "entity"
    canonical_id: UUID
    name: str
    position: int  # where the name starts in the question's tokens


def tokens(text: str) -> list[str]:
    return _TOKEN.findall(normalize_text(text).lower())


def find_names(question: str, names: Mapping[UUID, Sequence[str]], node_type: str) -> list[Anchor]:
    """Names (and aliases) that appear in the question as whole token sequences.

    A shorter name inside a longer one that also matched is dropped ("Kinetics" inside
    "Kinetics-600"), so one mention yields one anchor.
    """
    words = tokens(question)
    found: list[tuple[int, int, UUID, str]] = []
    for canonical_id, variants in names.items():
        for variant in variants:
            needle = tokens(variant)
            if not needle or len("".join(needle)) < MIN_NAME_CHARACTERS:
                continue
            if len(needle) == 1 and needle[0] in _STOP_NAMES:
                continue
            position = _find(words, needle)
            if position is not None:
                found.append((position, position + len(needle), canonical_id, variant))
                break
    found.sort(key=lambda item: (item[0], -(item[1] - item[0])))
    kept: list[tuple[int, int, UUID, str]] = []
    for item in found:
        inside = any(
            other[0] <= item[0] and item[1] <= other[1] and other[2] != item[2]
            and (other[1] - other[0]) > (item[1] - item[0])
            for other in found
        )  # fmt: skip
        if not inside:
            kept.append(item)
    return [Anchor(node_type, cid, name, start) for start, _, cid, name in kept]


def _find(words: Sequence[str], needle: Sequence[str]) -> int | None:
    size = len(needle)
    for index in range(len(words) - size + 1):
        if list(words[index : index + size]) == list(needle):
            return index
    return None


def has_citation_cue(question: str) -> bool:
    """Whether the question asks about citations ("cites", "builds on", "based on")."""
    return _CITATION_CUE.search(normalize_text(question)) is not None


def citation_direction(question: str, anchor: Anchor) -> CitationDirection | None:
    """Whether the question asks who cites the anchor, what it cites, or neither.

    A citation word after the anchor's name asks what the anchor cites ("Which works does
    WorldSim build on?"); before it, who cites the anchor ("Which papers build on WorldSim?").
    """
    match = _CITATION_CUE.search(normalize_text(question))
    if match is None:
        return None
    cue_position = len(tokens(normalize_text(question)[: match.start()]))
    return CitationDirection.CITED if cue_position > anchor.position else CitationDirection.CITING
