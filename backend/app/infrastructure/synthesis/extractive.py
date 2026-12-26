"""The built-in synthesizer: an answer made only of quotations.

It writes nothing of its own. It picks the sentences and table rows of the retrieved passages
that share the most terms with the question, rare terms counting more, and returns each one as a
statement that cites itself. A sentence is read in its place: the heading of its section, the
caption of its table and the name its paper goes by count as terms it is about, so "the
limitations of WorldSim" finds the sentences of that paper's Limitations section. Such an answer
is always faithful to its sources and needs no model; it does not reason, combine facts or
resolve what "it" refers to. When no sentence shares enough with the question it says that the
evidence is insufficient instead of offering a weak match.
"""

import math
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from app.domain.ai.budget import TokenBudget
from app.domain.common.text import normalize_text
from app.domain.documents.sentences import sentence_ranges
from app.domain.research.models import (
    Draft,
    DraftCitation,
    DraftStatement,
    Passage,
    SynthesizerIdentity,
)
from app.domain.research.planning import short_name
from app.domain.retrieval.lexical import terms
from app.domain.vocabulary import ChunkType

_MIN_LENGTH = 40
_MAX_LENGTH = 600
_MIN_LETTER_SHARE = 0.55
_RANK_PRIOR = 0.05


@dataclass(frozen=True, slots=True)
class _Unit:
    passage: Passage
    quote: str
    statement: str
    # Terms of the sentence or row itself.
    own: frozenset[str]
    # Terms of where it stands: section heading and table caption.
    place: frozenset[str]
    # Terms of the name the paper goes by.
    paper: frozenset[str]

    @property
    def terms(self) -> frozenset[str]:
        return self.own | self.place | self.paper


def _units(passage: Passage) -> list[_Unit]:
    text = passage.chunk.text
    name = short_name(passage.paper_title)
    paper = frozenset(terms(name)) if name else frozenset()
    heading = frozenset(terms(passage.chunk.heading_text or ""))
    units: list[_Unit] = []
    if passage.chunk.chunk_type is ChunkType.TABLE:
        lines = text.splitlines()
        caption = " ".join(line for line in lines if " | " not in line)
        place = heading | frozenset(terms(caption))
        for line in lines:
            if " | " in line:
                units.append(
                    _Unit(passage, line, line.strip(), frozenset(terms(line)), place, paper)
                )
        return units
    for start, end in sentence_ranges(text, 0, len(text)):
        quote = text[start:end]
        statement = normalize_text(quote)
        letters = sum(1 for char in statement if char.isalpha())
        if not _MIN_LENGTH <= len(statement) <= _MAX_LENGTH:
            continue
        if letters < _MIN_LETTER_SHARE * len(statement):
            continue  # loose numbers of a table in the text layer, not a sentence
        units.append(_Unit(passage, quote, statement, frozenset(terms(statement)), heading, paper))
    return units


class ExtractiveSynthesizer:
    def __init__(self, *, min_score: float = 0.34, min_shared_terms: int = 2) -> None:
        self._min_score = min_score
        self._min_shared = min_shared_terms

    @property
    def identity(self) -> SynthesizerIdentity:
        return SynthesizerIdentity(
            provider="builtin",
            model="extractive",
            prompt_name="extractive-selection",
            prompt_version="2",
            settings={"min_score": self._min_score, "min_shared_terms": self._min_shared},
        )

    def synthesize(
        self,
        question: str,
        passages: Sequence[Passage],
        *,
        max_statements: int,
        budget: TokenBudget | None = None,
    ) -> Draft:
        """``budget`` is part of the port and has nothing to limit here: no model is called."""
        wanted = set(terms(question))
        units = [unit for passage in passages for unit in _units(passage)]
        if not wanted or not units:
            return Draft(
                (), insufficient=True, note="no passage could be compared with the question"
            )

        frequency: Counter[str] = Counter()
        for unit in units:
            frequency.update(unit.terms)
        weights = {term: math.log(1.0 + len(units) / (1.0 + frequency[term])) for term in wanted}
        total = sum(weights.values()) or 1.0
        needed = min(self._min_shared, len(wanted))

        scored: list[tuple[float, int, _Unit]] = []
        for position, unit in enumerate(units):
            shared = wanted & unit.terms
            # Being in the right paper is not enough: something must match besides its name.
            if len(shared) < needed or not shared - unit.paper:
                continue
            score = sum(weights[term] for term in shared) / total
            if score < self._min_score:
                continue
            scored.append((score + _RANK_PRIOR / unit.passage.rank, position, unit))
        scored.sort(key=lambda item: (-item[0], item[1]))

        chosen: list[_Unit] = []
        for _, _, unit in scored:
            if len(chosen) == max_statements:
                break
            if any(_same(unit, other) for other in chosen):
                continue
            chosen.append(unit)
        if not chosen:
            return Draft(
                (),
                insufficient=True,
                note="no sentence of the retrieved passages shares enough terms with the question",
                notes={"units": len(units)},
            )
        return Draft(
            tuple(
                DraftStatement(unit.statement, (DraftCitation(unit.passage.key, unit.quote),))
                for unit in chosen
            ),
            notes={"units": len(units), "candidates": len(scored)},
        )


def _same(first: _Unit, second: _Unit) -> bool:
    """The same sentence twice: chunks overlap, and papers repeat their abstract."""
    if first.statement == second.statement:
        return True
    union = first.own | second.own
    return bool(union) and len(first.own & second.own) / len(union) > 0.8
