"""Characters that a reader cannot see and that therefore must not carry meaning.

Text from a document, and text a model wrote, can contain characters that show nothing or that
change how their neighbours are shown: control characters (PostgreSQL refuses NUL), halves of
surrogate pairs (which cannot be stored as UTF-8), marks that reverse the reading direction, and
zero-width, tag and filler characters that hide words inside other words. A person who compares
a quotation with the page cannot see any of them, but a model reads them all.

A document loses them when it is parsed (:func:`visible_text`). A model's reply that contains the
harmful ones is refused as a whole (:func:`has_forbidden_characters`): it was asked to copy text
that has none, so nothing is repaired.
"""

import re

# Never stored and never shown: control characters except tab and line break, surrogates,
# noncharacters, direction marks, and the invisible copy of ASCII in the tag block.
_FORBIDDEN = (
    "\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f"
    "\u061c\u200e\u200f\u202a-\u202e\u2066-\u2069"
    "\ud800-\udfff\ufdd0-\ufdef\ufffe\uffff"
    "\U000e0000-\U000e007f"
)
# Harmless in what people and models write (an emoji uses them), but invisible in a paper:
# line and paragraph separators, zero-width characters, fillers and variation selectors.
_INVISIBLE = (
    "\r\u115f\u1160\u180b-\u180f\u200b-\u200d\u2028\u2029\u2060-\u2065\u206a-\u206f"
    "\u3164\ufe00-\ufe0f\ufeff\uffa0\ufff0-\ufffc"
    "\U0001bca0-\U0001bca3\U0001d173-\U0001d17a\U000e0080-\U000e0fff"
)
_FORBIDDEN_PATTERN = re.compile(f"[{_FORBIDDEN}]")
_NOT_VISIBLE_PATTERN = re.compile(f"[{_FORBIDDEN}{_INVISIBLE}]")


def visible_text(text: str) -> str:
    """The text without the characters a reader cannot see. Soft hyphens stay: they show at the
    end of a line, and the comparison of quotations ignores them."""
    return _NOT_VISIBLE_PATTERN.sub("", text)


def printable_text(text: str) -> str:
    """The text without the characters that cannot be stored or that change the reading order."""
    return _FORBIDDEN_PATTERN.sub("", text)


def has_forbidden_characters(text: str) -> bool:
    return _FORBIDDEN_PATTERN.search(text) is not None
