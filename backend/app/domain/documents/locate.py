"""Finding quotations in a parsed document, and re-checking stored locators.

Verification layer V1 (Evidence and Citation Policy §5) asks whether the text an extractor
quoted exists in the source. The comparison uses the normalization of §6.1, so ligatures, curly
quotes and line breaks do not cause false failures, but the span that is stored is always the
exact source text at the matched position, never the extractor's copy of it.
"""

import re
import unicodedata
from dataclasses import dataclass, field
from enum import StrEnum

from app.domain.common.text import normalize_text
from app.domain.documents.parsed import ParsedDocument, ParsedTable
from app.domain.library.models import BoundingBox, CellRef

_SOFT_HYPHEN = "­"
_TRANSLATION = {
    "‘": "'", "’": "'", "‚": "'", "‛": "'",
    "“": '"', "”": '"', "„": '"', "‟": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-",
    "−": "-",
}  # fmt: skip
_LINE_BREAK_HYPHEN = re.compile(r"(?<=\w)-[ \t]*\n[ \t]*(?=[a-z])")
# Rule 5: inline citation markers, removed only when an extractor quote omitted them.
_CITATION_MARKERS = re.compile(
    r"\s?\[\d+(?:\s?[,\-]\s?\d+)*\]"
    r"|\s?\((?:[A-Z][\w\-']+(?:\s(?:et al\.|and|&)\s?[A-Z]?[\w\-']*)*,?\s\d{4}[a-z]?;?\s?)+\)"
)
_SPACE = re.compile(r"\s")

MIN_QUOTE_LENGTH = 12


@dataclass(frozen=True, slots=True)
class _Mapped:
    """Normalized text and, for every character of it, the offset it came from."""

    text: str
    origin: tuple[int, ...]

    def without(self, pattern: re.Pattern[str]) -> _Mapped:
        keep = [True] * len(self.text)
        for match in pattern.finditer(self.text):
            for index in range(match.start(), match.end()):
                keep[index] = False
        return _Mapped(
            "".join(c for c, k in zip(self.text, keep, strict=True) if k),
            tuple(o for o, k in zip(self.origin, keep, strict=True) if k),
        )


def _normalize_mapped(text: str) -> _Mapped:
    """The normalization of :func:`normalize_text`, keeping track of where each character was."""
    chars: list[str] = []
    origin: list[int] = []
    for index, char in enumerate(text):
        if char == _SOFT_HYPHEN:
            continue
        for piece in unicodedata.normalize("NFKC", char):
            chars.append(_TRANSLATION.get(piece, piece))
            origin.append(index)
    joined = "".join(chars)
    drop = [False] * len(joined)
    for match in _LINE_BREAK_HYPHEN.finditer(joined):
        for index in range(match.start(), match.end()):
            drop[index] = True
    out: list[str] = []
    out_origin: list[int] = []
    previous_space = True  # also trims leading whitespace
    for index, char in enumerate(joined):
        if drop[index]:
            continue
        if char.isspace():
            if previous_space:
                continue
            out.append(" ")
            out_origin.append(origin[index])
            previous_space = True
        else:
            out.append(char)
            out_origin.append(origin[index])
            previous_space = False
    if out and out[-1] == " ":
        out.pop()
        out_origin.pop()
    return _Mapped("".join(out), tuple(out_origin))


class SpanNotice(StrEnum):
    """What a reader should know about the place a text was found in, although it is there."""

    # The page shows a picture, as a scan does. The text lies invisibly over it and may differ.
    # Also added to the rules of a match.
    TEXT_OVER_IMAGE = "text_over_image"
    # The page also has text that cannot be seen. It was left out and is not evidence.
    HIDDEN_TEXT_ON_PAGE = "hidden_text_on_page"


@dataclass(frozen=True, slots=True)
class TextMatch:
    """Where a quotation was found in the document's text layer."""

    char_start: int
    char_end: int
    page_start: int
    page_end: int
    exact_text: str
    bounding_boxes: tuple[BoundingBox, ...]
    rules: tuple[str, ...]
    occurrences: int


@dataclass
class QuoteLocator:
    """Locates quotations in one document. Build once per document; it indexes the text."""

    document: ParsedDocument
    _base: _Mapped = field(init=False)
    _variants: dict[str, _Mapped] = field(init=False, default_factory=dict)

    def __post_init__(self) -> None:
        self._base = _normalize_mapped(self.document.text)

    def _variant(self, name: str) -> _Mapped:
        if name not in self._variants:
            if name == "citation_markers_removed":
                self._variants[name] = self._base.without(_CITATION_MARKERS)
            elif name == "whitespace_insensitive":
                self._variants[name] = self._base.without(_CITATION_MARKERS).without(_SPACE)
        return self._variants[name]

    def locate(
        self, quote: str, *, page_hint: int | None = None, min_length: int = MIN_QUOTE_LENGTH
    ) -> TextMatch | None:
        """Find ``quote``; None when it is absent or too short to identify one place."""
        needle = normalize_text(quote)
        if len(needle) < min_length:
            return None
        attempts: list[tuple[tuple[str, ...], _Mapped, str]] = [
            (("normalized",), self._base, needle)
        ]
        stripped = _CITATION_MARKERS.sub("", needle)
        attempts.append(
            (
                ("normalized", "citation_markers_removed"),
                self._variant("citation_markers_removed"),
                stripped,
            )
        )
        attempts.append(
            (("normalized", "citation_markers_removed", "whitespace_insensitive"),
             self._variant("whitespace_insensitive"), _SPACE.sub("", stripped))
        )  # fmt: skip
        for rules, haystack, candidate in attempts:
            if len(candidate) < min_length:
                continue
            positions = _find_all(haystack.text, candidate)
            if not positions:
                continue
            position = self._choose(haystack, positions, len(candidate), page_hint)
            start = haystack.origin[position]
            end = haystack.origin[position + len(candidate) - 1] + 1
            return self._match(start, end, rules, len(positions))
        return None

    def _choose(
        self, haystack: _Mapped, positions: list[int], length: int, page_hint: int | None
    ) -> int:
        if page_hint is not None:
            for position in positions:
                if self.document.page_at(haystack.origin[position]) == page_hint:
                    return position
        return positions[0]

    def _match(self, start: int, end: int, rules: tuple[str, ...], count: int) -> TextMatch:
        rules = with_notes(self.document, start, end, rules)
        return TextMatch(
            char_start=start,
            char_end=end,
            page_start=self.document.page_at(start),
            page_end=self.document.page_at(end - 1),
            exact_text=self.document.text[start:end],
            bounding_boxes=tuple(self.document.boxes(start, end)),
            rules=rules,
            occurrences=count,
        )

    def locate_range(self, start: int, end: int) -> TextMatch:
        """A match for a range already known, such as a caption or a section heading."""
        return self._match(start, end, ("parser_range",), 1)


def with_notes(
    document: ParsedDocument, start: int, end: int, rules: tuple[str, ...]
) -> tuple[str, ...]:
    """The rules by which a text was matched, with a note when the reader of the page sees only
    a picture of it. The note travels with the evidence to wherever it is shown."""
    return (
        (*rules, SpanNotice.TEXT_OVER_IMAGE.value) if document.is_over_image(start, end) else rules
    )


def with_page_notes(document: ParsedDocument, page: int, rules: tuple[str, ...]) -> tuple[str, ...]:
    """The same for a table cell, which has a page but no place in the text."""
    info = document.page(page)
    if info is None:
        return rules
    return with_notes(document, info.text_start, info.text_end, rules)


def locate_within(
    document: ParsedDocument,
    quote: str,
    start: int,
    end: int,
    *,
    min_length: int = MIN_QUOTE_LENGTH,
) -> TextMatch | None:
    """Find ``quote`` inside ``document.text[start:end]`` and nowhere else.

    Used when a quotation is attributed to one passage: an occurrence of the same words in
    another part of the paper does not make the attribution right.
    """
    needle = normalize_text(quote)
    if len(needle) < min_length:
        return None
    base = _normalize_mapped(document.text[start:end])
    without_markers = base.without(_CITATION_MARKERS)
    stripped = _CITATION_MARKERS.sub("", needle)
    attempts: list[tuple[tuple[str, ...], _Mapped, str]] = [
        (("normalized",), base, needle),
        (("normalized", "citation_markers_removed"), without_markers, stripped),
        (
            ("normalized", "citation_markers_removed", "whitespace_insensitive"),
            without_markers.without(_SPACE),
            _SPACE.sub("", stripped),
        ),
    ]
    for rules, haystack, candidate in attempts:
        if len(candidate) < min_length:
            continue
        positions = _find_all(haystack.text, candidate)
        if not positions:
            continue
        match_start = start + haystack.origin[positions[0]]
        match_end = start + haystack.origin[positions[0] + len(candidate) - 1] + 1
        return TextMatch(
            char_start=match_start,
            char_end=match_end,
            page_start=document.page_at(match_start),
            page_end=document.page_at(match_end - 1),
            exact_text=document.text[match_start:match_end],
            bounding_boxes=tuple(document.boxes(match_start, match_end)),
            rules=with_notes(document, match_start, match_end, rules),
            occurrences=len(positions),
        )
    return None


def _find_all(haystack: str, needle: str, limit: int = 50) -> list[int]:
    positions: list[int] = []
    start = haystack.find(needle)
    while start != -1 and len(positions) < limit:
        positions.append(start)
        start = haystack.find(needle, start + 1)
    return positions


# ------------------------------------------------------------------ locator checks
@dataclass(frozen=True, slots=True)
class RuleOutcome:
    rule: str
    passed: bool
    reason: str | None = None

    def as_json(self) -> dict[str, object]:
        return {"rule": self.rule, "passed": self.passed, "reason": self.reason}


def check_text_locator(
    document: ParsedDocument,
    *,
    char_start: int,
    char_end: int,
    page_start: int,
    page_end: int,
    normalized_text: str,
) -> RuleOutcome:
    """Rule R3 for a text span: the parse output at the offsets equals the recorded text."""
    if char_end > len(document.text):
        return RuleOutcome("R3", False, "offsets_beyond_document")
    if normalize_text(document.text[char_start:char_end]) != normalized_text:
        return RuleOutcome("R3", False, "text_mismatch")
    if document.page_at(char_start) != page_start or document.page_at(char_end - 1) != page_end:
        return RuleOutcome("R3", False, "page_mismatch")
    return RuleOutcome("R3", True)


def check_table_locator(
    table: ParsedTable, cells: tuple[CellRef, ...], normalized_text: str
) -> RuleOutcome:
    """Rule R3 for a table span: every cell exists and the recorded text is theirs."""
    texts: list[str] = []
    for ref in cells:
        cell = table.cell(ref.row, ref.column)
        if cell is None:
            return RuleOutcome("R3", False, "cell_missing")
        texts.append(cell.text)
    if normalize_text(" ".join(texts)) != normalized_text:
        return RuleOutcome("R3", False, "text_mismatch")
    return RuleOutcome("R3", True)


def check_geometry(
    document: ParsedDocument, boxes: tuple[BoundingBox, ...], page_start: int, page_end: int
) -> RuleOutcome:
    """Rule R4: every box lies on a page of the span and within that page."""
    tolerance = 1.0
    for box in boxes:
        page = document.page(box.page)
        if page is None or not page_start <= box.page <= page_end:
            return RuleOutcome("R4", False, "box_off_page")
        if (
            box.x0 < -tolerance
            or box.y0 < -tolerance
            or box.x1 > page.width + tolerance
            or box.y1 > page.height + tolerance
        ):
            return RuleOutcome("R4", False, "box_outside_page")
    return RuleOutcome("R4", True)
