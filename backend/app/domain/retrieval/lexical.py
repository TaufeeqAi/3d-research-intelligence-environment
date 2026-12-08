"""Terms and BM25 weights for keyword retrieval.

The index applies the inverse document frequency; this module supplies the rest of BM25: which
terms a text contains and how much each occurrence counts given the length of the text. Terms
are keyed by a stable hash, so the same text always produces the same sparse vector, on any
machine, with no vocabulary file to keep in step with the index.
"""

import hashlib
import re
import unicodedata
from collections import Counter
from dataclasses import dataclass

from app.domain.retrieval.models import SparseVector

SPARSE_ENCODER_VERSION = "bm25-hash32-1"

_WORD = re.compile(r"[a-z0-9]+(?:[-'][a-z0-9]+)*")
_STOPWORD_LIST = """
a an and are as at be been but by can did do does for from had has have how if in into is it its
of on or our than that the their them then there these they this those to was we were what when
where which while who why will with would you your not no
"""
_STOPWORDS = frozenset(_STOPWORD_LIST.split())
_MAX_INDEX = 2**32 - 1


def _stem(word: str) -> str:
    """A conservative plural stemmer: enough to match 'models' with 'model' and 'reaches'
    with 'reach'."""
    if len(word) > 4 and word.endswith("ies"):
        return word[:-3] + "y"
    if len(word) > 4 and word.endswith(("ches", "shes", "xes", "sses")):
        return word[:-2]
    if len(word) > 3 and word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def terms(text: str) -> list[str]:
    """Index terms of ``text``, in order, with repeats.

    A hyphenated name contributes its parts and its joined form, so ``Kinetics-600``,
    ``Kinetics 600`` and ``Kinetics600`` share terms.
    """
    folded = unicodedata.normalize("NFKC", text).lower()
    found: list[str] = []
    for match in _WORD.finditer(folded):
        word = match.group(0)
        parts = [part for part in re.split(r"[-']", word) if part]
        for part in parts:
            if part not in _STOPWORDS:
                found.append(_stem(part))
        if len(parts) > 1:
            found.append("".join(parts))
    return found


def term_index(term: str) -> int:
    digest = hashlib.blake2b(term.encode("utf-8"), digest_size=4).digest()
    return int.from_bytes(digest, "big") & _MAX_INDEX


@dataclass(frozen=True, slots=True)
class Bm25Encoder:
    """BM25 term weights without the IDF factor, which the index applies at query time."""

    k1: float = 1.2
    b: float = 0.75
    # Typical chunk length in terms; fixed so a chunk's vector does not depend on the corpus.
    average_length: float = 160.0

    @property
    def version(self) -> str:
        return f"{SPARSE_ENCODER_VERSION}:{self.k1}:{self.b}:{self.average_length}"

    def document(self, text: str) -> SparseVector:
        found = terms(text)
        if not found:
            return SparseVector((), ())
        norm = self.k1 * (1 - self.b + self.b * len(found) / self.average_length)
        weights: dict[int, float] = {}
        for term, frequency in Counter(found).items():
            weight = frequency * (self.k1 + 1) / (frequency + norm)
            index = term_index(term)
            weights[index] = max(weights.get(index, 0.0), weight)
        return _vector(weights)

    def query(self, text: str) -> SparseVector:
        return _vector({term_index(term): 1.0 for term in set(terms(text))})


def _vector(weights: dict[int, float]) -> SparseVector:
    ordered = sorted(weights.items())
    return SparseVector(
        tuple(index for index, _ in ordered), tuple(round(value, 6) for _, value in ordered)
    )
