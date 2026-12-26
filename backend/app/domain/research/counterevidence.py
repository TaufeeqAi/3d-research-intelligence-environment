"""Looking for evidence against a statement (Evidence Policy rule C7, requirement C4).

A counter-evidence search asks, for one statement, which passages of the searched papers might
contradict or qualify it. Its outcome is reported either way, including "none found in the
searched scope", so an answer or a hypothesis says what was looked for, not only what was found.

Two judges read the candidate passages:

* the built-in judge (``counter-cues-1``) needs no model. It picks sentences that share at
  least two content words with the statement and contain a contrast or negation cue
  ("however", "does not", "fails to", "only when", "worse"). It cannot tell a contradiction
  from a caveat, so everything it finds is marked as *qualifying* and says which cue it saw;
* the Claude judge reads each candidate and answers ``contradicts``, ``qualifies`` or
  ``unrelated`` with a verbatim quote.

Either way the quote is located in its passage by code before it is shown, exactly like a
citation (V1 and the locator rules), so a finding always opens at a place in a paper.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any

from app.domain.ai.budget import TokenBudget
from app.domain.documents.sentences import sentence_ranges
from app.domain.research.models import Passage
from app.domain.retrieval.lexical import terms
from app.domain.vocabulary import ChunkType

COUNTER_CUES_VERSION = "counter-cues-1"
MIN_SHARED_TERMS = 2
NONE_FOUND = "None found in the searched scope."


class Relation(StrEnum):
    CONTRADICTS = "contradicts"
    QUALIFIES = "qualifies"


@dataclass(frozen=True, slots=True)
class CounterFinding:
    passage_key: str
    relation: Relation
    quote: str
    reason: str


@dataclass(frozen=True, slots=True)
class JudgeIdentity:
    provider: str
    model: str
    prompt_name: str
    prompt_version: str
    prompt_template: str
    settings: Mapping[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "prompt_name": self.prompt_name,
            "prompt_version": self.prompt_version,
            "settings": dict(self.settings),
        }


@dataclass(frozen=True, slots=True)
class CounterOutcome:
    findings: tuple[CounterFinding, ...]
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate_usd: Decimal | None = None
    notes: Mapping[str, Any] = field(default_factory=dict)


_CUE = re.compile(
    r"\b(however|but|although|though|whereas|in contrast|contrary to|unlike|"
    r"fail(?:s|ed)? to|(?:does|do|did|is|are|was|were)\s*n[o']t|cannot|can't|"
    r"no (?:significant |clear |measurable )?(?:improvement|benefit|gain|effect|difference)|"
    r"worse|degrad\w*|drops?|declin\w*|only (?:when|if|for|on)|limited to|limitations?|"
    r"struggles?|underperform\w*|inferior|not (?:improve\w*|help\w*|better))\b",
    re.IGNORECASE,
)


def contrast_cue(sentence: str) -> str | None:
    match = _CUE.search(sentence)
    return match.group(0) if match else None


def _sentences(text: str) -> list[str]:
    return [
        text[start:end].strip()
        for start, end in sentence_ranges(text, 0, len(text))
        if text[start:end].strip()
    ]


class CueJudge:
    """The built-in counter-evidence judge: shared words and a contrast cue."""

    @property
    def identity(self) -> JudgeIdentity:
        return JudgeIdentity(
            provider="builtin",
            model="contrast-cues",
            prompt_name=COUNTER_CUES_VERSION,
            prompt_version="1",
            prompt_template=_CUE.pattern,
            settings={"min_shared_terms": MIN_SHARED_TERMS},
        )

    def judge(
        self,
        statement: str,
        passages: Sequence[Passage],
        *,
        max_findings: int,
        budget: TokenBudget | None = None,
    ) -> CounterOutcome:
        """``budget`` is part of the port and has nothing to limit here: no model is called."""
        wanted = set(terms(statement))
        scored: list[tuple[tuple[int, int], CounterFinding]] = []
        for passage in passages:
            if passage.chunk.chunk_type is not ChunkType.TEXT:
                continue
            best: tuple[tuple[int, int], CounterFinding] | None = None
            for sentence in _sentences(passage.chunk.text):
                cue = contrast_cue(sentence)
                if cue is None:
                    continue
                shared = wanted & set(terms(sentence))
                if len(shared) < MIN_SHARED_TERMS:
                    continue
                words = ", ".join(sorted(shared)[:4])
                finding = CounterFinding(
                    passage_key=passage.key,
                    relation=Relation.QUALIFIES,
                    quote=sentence,
                    reason=f"Shares {words} with the statement and says “{cue}”; "
                    "not checked by a model.",
                )
                score = (len(shared), -passage.rank)
                if best is None or score > best[0]:
                    best = (score, finding)
            if best is not None:
                scored.append(best)
        scored.sort(key=lambda item: item[0], reverse=True)
        return CounterOutcome(tuple(finding for _, finding in scored[:max_findings]))
