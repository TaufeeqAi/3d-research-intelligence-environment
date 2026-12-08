"""Text normalization used to compare evidence (Evidence and Citation Policy §6.1).

Normalization is for comparison only. The exact text is always stored and displayed as it was
extracted. Case is never folded: model and dataset names are case-sensitive in practice.

Rule 5 of the policy (removing inline citation markers) applies only when an extractor quote is
compared with the source, so it belongs to the verifier and is deliberately not applied here.
"""

import hashlib
import re
import unicodedata

from app.domain.common.errors import InvalidInputError

_SOFT_HYPHEN = "\u00ad"
_TRANSLATION = str.maketrans(
    {
        # typographic single quotes
        "\u2018": "'",
        "\u2019": "'",
        "\u201a": "'",
        "\u201b": "'",
        # typographic double quotes
        "\u201c": '"',
        "\u201d": '"',
        "\u201e": '"',
        "\u201f": '"',
        # hyphen and dash variants, and the minus sign
        "\u2010": "-",
        "\u2011": "-",
        "\u2012": "-",
        "\u2013": "-",
        "\u2014": "-",
        "\u2015": "-",
        "\u2212": "-",
    }
)
# A hyphen at a line end followed by a lowercase letter is a word broken across lines.
_LINE_BREAK_HYPHEN = re.compile(r"(?<=\w)-[ \t]*\r?\n[ \t]*(?=[a-z])")
_WHITESPACE = re.compile(r"\s+")


def normalize_text(value: str) -> str:
    if "\x00" in value:
        raise InvalidInputError("text must not contain NUL characters")
    text = unicodedata.normalize("NFKC", value)
    text = text.replace(_SOFT_HYPHEN, "")
    text = text.translate(_TRANSLATION)
    text = _LINE_BREAK_HYPHEN.sub("", text)
    return _WHITESPACE.sub(" ", text).strip()


def content_hash(normalized_text: str) -> str:
    """SHA-256 of the normalized text, as lowercase hex. Mirrors the database check."""
    return hashlib.sha256(normalized_text.encode("utf-8")).hexdigest()


_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def require_sha256(value: str, field: str) -> str:
    candidate = value.strip().lower()
    if not _SHA256.fullmatch(candidate):
        raise InvalidInputError(f"{field} must be a SHA-256 digest in hexadecimal")
    return candidate
