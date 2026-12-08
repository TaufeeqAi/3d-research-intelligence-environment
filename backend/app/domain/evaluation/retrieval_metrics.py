"""Retrieval metrics (Metric Definitions §6), computed by code from ranked chunks and gold spans.

The unit of relevance is the gold span, under the span-hit rule of §1.3: a retrieved chunk is a
hit for a gold span when it comes from the same paper version and contains at least half of the
span's characters, both aligned to the same parse output. A span split over several retrieved
chunks is hit when they cover half of it together and all of them are in the top k.

Two details the definitions leave open are fixed here and nowhere else:

* A gold span in a table is aligned to the table, not to offsets, because a table chunk is
  written from cells. Its characters are those of its values; a table chunk of that table
  contains a value when it prints it.
* In nDCG a gold span earns its gain once, at the first chunk that hits it. A chunk that hits
  several spans earns the sum of their gains, and the result is capped at 1.
"""

import math
import random
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.domain.common.text import normalize_text

HIT_SHARE = 0.5
RANK_CUTOFF = 10
RECALL_AT = (1, 3, 5, 10)
PRECISION_AT = (5, 10)
RESAMPLES = 1000
_SEED = 20260610
_TOKEN_EDGES = re.compile(r"^[^\w.+-]+|[^\w%]+$")


def value_tokens(text: str) -> tuple[str, ...]:
    """The values of a table span or table chunk, compared without case or separators."""
    tokens = (_TOKEN_EDGES.sub("", part) for part in normalize_text(text).casefold().split())
    return tuple(token for token in tokens if token)


@dataclass(frozen=True, slots=True)
class AlignedSpan:
    """A gold span placed in the parse output that the chunks were cut from."""

    span_id: str
    paper_version_id: UUID
    relevance: int
    counterevidence: bool = False
    # A span of running text: offsets into the text layer.
    char_start: int | None = None
    char_end: int | None = None
    # A span in a table: the table and the values that make it up.
    table_id: UUID | None = None
    tokens: tuple[str, ...] = ()

    @property
    def size(self) -> int:
        if self.char_start is not None and self.char_end is not None:
            return self.char_end - self.char_start
        return sum(len(token) for token in self.tokens)


@dataclass(frozen=True, slots=True)
class RankedChunk:
    paper_version_id: UUID
    char_start: int | None = None
    char_end: int | None = None
    table_id: UUID | None = None
    text: str = ""


def covered(chunk: RankedChunk, span: AlignedSpan) -> frozenset[int]:
    """Which characters of the gold span the chunk contains, as positions within the span."""
    if chunk.paper_version_id != span.paper_version_id:
        return frozenset()
    if span.char_start is not None and span.char_end is not None:
        if chunk.char_start is None or chunk.char_end is None:
            return frozenset()
        low, high = max(chunk.char_start, span.char_start), min(chunk.char_end, span.char_end)
        return frozenset(range(low - span.char_start, high - span.char_start))
    if span.table_id is None or chunk.table_id != span.table_id:
        return frozenset()
    printed = set(value_tokens(chunk.text))
    positions: set[int] = set()
    offset = 0
    for token in span.tokens:
        if token in printed:
            positions.update(range(offset, offset + len(token)))
        offset += len(token)
    return frozenset(positions)


def hits(
    ranked: Sequence[RankedChunk], spans: Sequence[AlignedSpan], k: int
) -> dict[str, tuple[int, ...]]:
    """Gold spans hit within the top ``k``, each with the ranks of the chunks that hit it.

    A chunk that alone holds half of the span is a hit chunk for it. When no single chunk does
    but several do together, each of them is.
    """
    found: dict[str, tuple[int, ...]] = {}
    for span in spans:
        if span.size <= 0:
            continue
        needed = HIT_SHARE * span.size
        alone: list[int] = []
        parts: list[int] = []
        union: set[int] = set()
        for rank, chunk in enumerate(ranked[:k], start=1):
            part = covered(chunk, span)
            if not part:
                continue
            parts.append(rank)
            union |= part
            if len(part) >= needed:
                alone.append(rank)
        if alone:
            found[span.span_id] = tuple(alone)
        elif len(union) >= needed:
            found[span.span_id] = tuple(parts)
    return found


@dataclass(frozen=True, slots=True)
class QuestionScores:
    question_id: str
    gold_spans: int
    recall: dict[int, float]
    precision: dict[int, float]
    reciprocal_rank: float
    ndcg: float
    # None when the question has no counter-evidence spans.
    counterevidence_recall: float | None
    first_hit_rank: int | None
    missed: tuple[str, ...]

    def value(self, metric: str) -> float | None:
        name, _, cutoff = metric.partition("@")
        if name == "recall":
            return self.recall[int(cutoff)]
        if name == "precision":
            return self.precision[int(cutoff)]
        if name == "mrr":
            return self.reciprocal_rank
        if name == "ndcg":
            return self.ndcg
        if name == "counterevidence_recall":
            return self.counterevidence_recall
        raise KeyError(metric)

    def as_json(self) -> dict[str, Any]:
        return {
            "question_id": self.question_id,
            "gold_spans": self.gold_spans,
            **{f"recall@{k}": round(value, 4) for k, value in self.recall.items()},
            **{f"precision@{k}": round(value, 4) for k, value in self.precision.items()},
            "reciprocal_rank": round(self.reciprocal_rank, 4),
            f"ndcg@{RANK_CUTOFF}": round(self.ndcg, 4),
            "counterevidence_recall": self.counterevidence_recall,
            "first_hit_rank": self.first_hit_rank,
            "missed_spans": list(self.missed),
        }


METRICS = (
    *(f"recall@{k}" for k in RECALL_AT),
    *(f"precision@{k}" for k in PRECISION_AT),
    "mrr",
    f"ndcg@{RANK_CUTOFF}",
    "counterevidence_recall",
)


def _gain(relevance: int) -> float:
    return float(2**relevance - 1)


def _ndcg(ranked: Sequence[RankedChunk], spans: Sequence[AlignedSpan]) -> float:
    relevance = {span.span_id: span.relevance for span in spans if span.size > 0}
    first: dict[int, float] = {}
    for span_id, ranks in hits(ranked, spans, RANK_CUTOFF).items():
        first[min(ranks)] = first.get(min(ranks), 0.0) + _gain(relevance[span_id])
    dcg = sum(gain / math.log2(rank + 1) for rank, gain in first.items())
    ideal = sorted(relevance.values(), reverse=True)[:RANK_CUTOFF]
    best = sum(_gain(value) / math.log2(rank + 1) for rank, value in enumerate(ideal, start=1))
    return min(dcg / best, 1.0) if best else 0.0


def score_question(
    question_id: str, ranked: Sequence[RankedChunk], spans: Sequence[AlignedSpan]
) -> QuestionScores:
    """Scores of one question. ``spans`` are all its gold spans; one that could not be aligned
    has no size and can never be hit, so it counts against recall instead of vanishing."""
    total = len(spans)
    recall: dict[int, float] = {}
    for k in RECALL_AT:
        recall[k] = len(hits(ranked, spans, k)) / total if total else 0.0
    precision: dict[int, float] = {}
    for k in PRECISION_AT:
        hit_chunks = {rank for ranks in hits(ranked, spans, k).values() for rank in ranks}
        precision[k] = len(hit_chunks) / k
    at_cutoff = hits(ranked, spans, RANK_CUTOFF)
    first = min((min(ranks) for ranks in at_cutoff.values()), default=None)
    counter = [span for span in spans if span.counterevidence]
    return QuestionScores(
        question_id=question_id,
        gold_spans=total,
        recall=recall,
        precision=precision,
        reciprocal_rank=1.0 / first if first else 0.0,
        ndcg=_ndcg(ranked, spans),
        counterevidence_recall=(
            sum(1 for span in counter if span.span_id in at_cutoff) / len(counter)
            if counter
            else None
        ),
        first_hit_rank=first,
        missed=tuple(span.span_id for span in spans if span.span_id not in at_cutoff),
    )


# ----------------------------------------------------------------------- aggregation
@dataclass(frozen=True, slots=True)
class Estimate:
    """A mean over questions with its bootstrap 95% confidence interval."""

    mean: float
    low: float
    high: float
    n: int

    def as_json(self) -> dict[str, float | int]:
        return {
            "mean": round(self.mean, 4),
            "ci95_low": round(self.low, 4),
            "ci95_high": round(self.high, 4),
            "n": self.n,
        }


def bootstrap_mean(
    values: Sequence[float], *, resamples: int = RESAMPLES, seed: int = _SEED
) -> Estimate | None:
    """Mean of ``values`` with a percentile bootstrap interval, resampling whole questions.

    The generator is seeded, so the same scores always give the same interval.
    """
    n = len(values)
    if n == 0:
        return None
    mean = sum(values) / n
    if n == 1 or resamples <= 0:
        return Estimate(mean, mean, mean, n)
    generator = random.Random(seed)  # noqa: S311 - statistics, not security
    means = sorted(sum(generator.choices(values, k=n)) / n for _ in range(resamples))
    return Estimate(mean, _percentile(means, 0.025), _percentile(means, 0.975), n)


def paired_difference(
    baseline: Sequence[float], candidate: Sequence[float], *, resamples: int = RESAMPLES
) -> Estimate | None:
    """Mean of ``candidate - baseline`` over the same questions, with its interval. The two
    runs are paired by question, as a comparison of releases requires (Benchmark Spec §7)."""
    if len(baseline) != len(candidate):
        raise ValueError("paired runs must cover the same questions")
    return bootstrap_mean(
        [new - old for old, new in zip(baseline, candidate, strict=True)], resamples=resamples
    )


def _percentile(ordered: Sequence[float], share: float) -> float:
    position = share * (len(ordered) - 1)
    lower = math.floor(position)
    upper = min(lower + 1, len(ordered) - 1)
    return ordered[lower] + (ordered[upper] - ordered[lower]) * (position - lower)


def summarize(
    scores: Sequence[QuestionScores], *, resamples: int = RESAMPLES
) -> dict[str, dict[str, float | int] | None]:
    summary: dict[str, dict[str, float | int] | None] = {}
    for metric in METRICS:
        values = [value for item in scores if (value := item.value(metric)) is not None]
        estimate = bootstrap_mean(values, resamples=resamples)
        summary[metric] = estimate.as_json() if estimate else None
    return summary


def percentile(values: Sequence[float], share: float) -> float | None:
    return _percentile(sorted(values), share) if values else None
