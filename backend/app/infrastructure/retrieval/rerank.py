"""Rerankers. A reranker reorders the fused candidates; whether it helps is decided by the
retrieval benchmark, not assumed (ADR-007), so the default is none."""

import itertools
import math
from collections import Counter
from collections.abc import Sequence

from app.domain.retrieval.lexical import terms

_PAIR_WEIGHT = 0.25


class LexicalReranker:
    """Scores a text by the share of the question's terms it contains, rare terms counting
    more, plus a little for terms that appear next to each other as they do in the question."""

    @property
    def name(self) -> str:
        return "lexical-coverage-1"

    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        wanted = terms(query)
        if not wanted or not texts:
            return [0.0] * len(texts)
        text_terms = [terms(text) for text in texts]
        frequency: Counter[str] = Counter()
        for found in text_terms:
            frequency.update(set(found))
        weights = {
            term: math.log(1.0 + len(texts) / (1.0 + frequency[term])) for term in set(wanted)
        }
        total = sum(weights.values()) or 1.0
        pairs = set(itertools.pairwise(wanted))
        scores: list[float] = []
        for found in text_terms:
            present = set(found)
            coverage = sum(weight for term, weight in weights.items() if term in present) / total
            adjacent = set(itertools.pairwise(found))
            together = len(pairs & adjacent) / len(pairs) if pairs else 0.0
            scores.append(round(coverage + _PAIR_WEIGHT * together, 6))
        return scores
