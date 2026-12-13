"""Choosing communities for a question about the corpus as a whole.

Communities are ranked by BM25 over the text of their reports and the names of their members.
Only words that can tell communities apart count: words about the papers themselves rather
than what they are about ("the main themes across the papers") and words found in every
report say nothing about which community a question is after.
Microsoft's GraphRAG instead asks a model to rate every report against the question (a "map"
step) and to merge the ratings (a "reduce" step). That costs one model call per report on every
question and makes the choice depend on a model's reading of generated text. Here the choice
is lexical and repeatable, and the reports only select evidence: what the answer cites are
the evidence spans of the chosen communities, checked as every other citation is.
"""

import math
from collections import Counter
from collections.abc import Hashable, Mapping

from app.domain.retrieval.lexical import terms

K1 = 1.2
B = 0.75
# Words that describe the corpus, not its content (compared after stemming).
CORPUS_WORDS = frozenset(
    terms(
        "paper papers work works study studies article articles publication publications "
        "literature corpus collection library project community communities theme themes "
        "topic topics trend trends area areas direction directions research main overall "
        "across general broad broadly approach approaches idea ideas mention mentions cite "
        "cites cited say says report reports"
    )
)


def rank[K: Hashable](
    question: str, documents: Mapping[K, str], *, ordering: Mapping[K, str] | None = None
) -> list[tuple[K, float]]:
    """Documents that share a telling term with the question, best first, with their BM25
    score. A term is telling unless it is one of ``CORPUS_WORDS`` or, among several
    documents, is found in all of them.

    ``ordering`` breaks ties between equal scores; without it the key's text is used.
    """
    wanted = set(terms(question)) - CORPUS_WORDS
    if not wanted or not documents:
        return []
    bags = {key: Counter(terms(text)) for key, text in documents.items()}
    lengths = {key: sum(bag.values()) for key, bag in bags.items()}
    average = sum(lengths.values()) / len(bags) or 1.0
    count = len(bags)
    frequency = {term: sum(1 for bag in bags.values() if term in bag) for term in wanted}
    if count > 1:
        wanted = {term for term in wanted if frequency[term] < count}
    scores: dict[K, float] = {}
    for key, bag in bags.items():
        score = 0.0
        for term in wanted:
            occurrences = bag.get(term, 0)
            if not occurrences:
                continue
            idf = math.log(1 + (count - frequency[term] + 0.5) / (frequency[term] + 0.5))
            norm = occurrences + K1 * (1 - B + B * lengths[key] / average)
            score += idf * occurrences * (K1 + 1) / norm
        if score > 0:
            scores[key] = score
    order = ordering or {key: str(key) for key in scores}
    return sorted(scores.items(), key=lambda item: (-item[1], order.get(item[0], "")))
