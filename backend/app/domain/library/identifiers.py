"""Canonical forms of publication identifiers, so the same paper is recognized twice."""

import re
from dataclasses import dataclass

from app.domain.common.errors import InvalidInputError
from app.domain.vocabulary import PaperIdentifierScheme

_DOI_PREFIXES = ("https://doi.org/", "http://doi.org/", "https://dx.doi.org/", "http://dx.doi.org/")
_DOI = re.compile(r"^10\.\d{4,9}/\S+$")
_ARXIV_PREFIXES = ("https://arxiv.org/abs/", "http://arxiv.org/abs/", "https://arxiv.org/pdf/")
_ARXIV_NEW = re.compile(r"^\d{4}\.\d{4,5}$")
_ARXIV_OLD = re.compile(r"^[a-z-]+(\.[a-z]{2})?/\d{7}$")
_ARXIV_VERSION = re.compile(r"v\d+$")


@dataclass(frozen=True, slots=True)
class PaperIdentifier:
    scheme: PaperIdentifierScheme
    value: str


def _strip_prefix(value: str, prefixes: tuple[str, ...]) -> str:
    lowered = value.lower()
    for prefix in prefixes:
        if lowered.startswith(prefix):
            return value[len(prefix) :]
    return value


def normalize_identifier(scheme: PaperIdentifierScheme, raw: str) -> PaperIdentifier:
    value = raw.strip()
    if not value:
        raise InvalidInputError(f"{scheme.value} identifier must not be empty")

    if scheme is PaperIdentifierScheme.DOI:
        # DOIs are case-insensitive; lowercase is the comparison form.
        value = _strip_prefix(_strip_prefix(value, _DOI_PREFIXES), ("doi:",)).strip().lower()
        if not _DOI.fullmatch(value):
            raise InvalidInputError(f"'{raw}' is not a valid DOI")
    elif scheme is PaperIdentifierScheme.ARXIV_ID:
        value = _strip_prefix(_strip_prefix(value, _ARXIV_PREFIXES), ("arxiv:",)).strip()
        value = value.removesuffix(".pdf")
        # The version suffix identifies a paper version, not the paper (ontology §3.2).
        value = _ARXIV_VERSION.sub("", value).lower()
        if not (_ARXIV_NEW.fullmatch(value) or _ARXIV_OLD.fullmatch(value)):
            raise InvalidInputError(f"'{raw}' is not a valid arXiv identifier")
    return PaperIdentifier(scheme, value)
