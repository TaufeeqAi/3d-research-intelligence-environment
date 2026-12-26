"""Sentence and paragraph boundaries in a parsed document's text layer.

Every range returned here is a pair of offsets into the text it was given, so a sentence can
always be quoted exactly and located again (locator rule R3). Nothing is rewritten.
"""

import re
from collections.abc import Iterator

# Abbreviations that end with a full stop without ending a sentence.
_ABBREVIATIONS = re.compile(
    r"(?:\bet al|\be\.g|\bi\.e|\bFig|\bFigs|\bEq|\bEqs|\bSec|\bvs|\bcf|\bapprox|\bresp|\bTab|"
    r"\bNo|\bal)\.$"
)
# Longer than any of them with its full stop. The search looks no further back: a text full of
# abbreviations would otherwise be read again from the start of the sentence at each of them.
_LONGEST_ABBREVIATION = 12
_SENTENCE_END = re.compile(r"[.!?][\"')\]]*(?=\s+[A-Z0-9(\[\"'])")
_PARAGRAPH_BREAK = re.compile(r"\n[ \t]*\n\s*")


def ends_with_abbreviation(text: str, start: int, end: int) -> bool:
    """Whether ``text[start:end]`` ends with an abbreviation rather than a sentence."""
    return _ABBREVIATIONS.search(text, max(start, end - _LONGEST_ABBREVIATION), end) is not None


def _trimmed(text: str, start: int, end: int) -> tuple[int, int] | None:
    while start < end and text[start].isspace():
        start += 1
    while end > start and text[end - 1].isspace():
        end -= 1
    return (start, end) if start < end else None


def paragraph_ranges(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Blocks separated by blank lines, without surrounding whitespace."""
    position = start
    for match in _PARAGRAPH_BREAK.finditer(text, start, end):
        block = _trimmed(text, position, match.start())
        if block is not None:
            yield block
        position = match.end()
    block = _trimmed(text, position, end)
    if block is not None:
        yield block


def sentence_ranges(text: str, start: int, end: int) -> Iterator[tuple[int, int]]:
    """Sentences of ``text[start:end]``; a paragraph break always ends a sentence."""
    for block_start, block_end in paragraph_ranges(text, start, end):
        position = block_start
        for match in _SENTENCE_END.finditer(text, block_start, block_end):
            if ends_with_abbreviation(text, position, match.end()):
                continue
            sentence = _trimmed(text, position, match.end())
            if sentence is not None:
                yield sentence
            position = match.end()
        sentence = _trimmed(text, position, block_end)
        if sentence is not None:
            yield sentence
