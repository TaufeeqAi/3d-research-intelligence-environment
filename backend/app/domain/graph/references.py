"""Reading a paper's reference list and the places in its text that cite each entry.

Rules only; nothing here calls a model. The reader handles the three common layouts:

* bracketed labels, ``[12] A. Author. Title. Venue, 2023.``, cited in the text as ``[12]``,
  ``[3, 12]`` or ``[3-5]``;
* numbered labels, ``12. A. Author. ...``, cited the same way;
* unlabelled entries in author-year style, told apart by their hanging indent and cited as
  ``Author et al. (2023)`` or ``(Author and Other, 2023)``.

An entry is resolved to a paper of the workspace by DOI, then arXiv identifier, then by the
paper's title appearing in the entry. A title match needs a title long enough to be specific.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from uuid import UUID

from app.domain.common.errors import DomainError
from app.domain.common.text import normalize_text
from app.domain.documents.parsed import ParsedDocument, TextLine
from app.domain.documents.sentences import sentence_ranges
from app.domain.library.identifiers import normalize_identifier
from app.domain.vocabulary import PaperIdentifierScheme, SectionKind

READER_VERSION = "references-1"

MAX_ENTRIES = 500
MAX_MENTIONS_PER_ENTRY = 20
MAX_RANGE = 30
# A title shorter than this could match an unrelated entry by accident.
MIN_TITLE_CHARACTERS = 16
MIN_TITLE_WORDS = 3

_BRACKET_LABEL = re.compile(r"^\s*\[(\d{1,3})\]\s*")
_DOTTED_LABEL = re.compile(r"^\s*(\d{1,3})\.\s+(?=\S)")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+)", re.IGNORECASE)
_ARXIV = re.compile(r"(?:arxiv[:\s]*|arxiv\.org/abs/)(\d{4}\.\d{4,5})(?:v\d+)?", re.IGNORECASE)
_YEAR = re.compile(r"\b((?:19|20)\d{2})[a-z]?\b")
# Ranges may be written with a hyphen or an en dash; names may contain an apostrophe.
_DASH = chr(0x2013)
_APOSTROPHE = chr(0x2019)
_NUMERIC_MARKER = re.compile(rf"\[(\d{{1,3}}(?:\s*[,;{_DASH}-]\s*\d{{1,3}})*)\]")
_AUTHOR_YEAR = re.compile(
    rf"\b([A-Z][A-Za-z'{_APOSTROPHE}\-]+)"
    rf"(?:\s+et\s+al\.?|\s+(?:and|&)\s+[A-Z][A-Za-z'{_APOSTROPHE}\-]+)?"
    r",?\s*\(?((?:19|20)\d{2})[a-z]?\)?"
)
_WORD = re.compile(r"[0-9a-z]+")


@dataclass(frozen=True, slots=True)
class ReferenceEntry:
    ordinal: int
    label: str | None
    number: int | None
    char_start: int
    char_end: int
    text: str
    doi: str | None
    arxiv_id: str | None
    year: int | None

    def parsed(self) -> dict[str, object]:
        fields: dict[str, object] = {"text": normalize_text(self.text)}
        if self.doi:
            fields["doi"] = self.doi
        if self.arxiv_id:
            fields["arxiv_id"] = self.arxiv_id
        if self.year:
            fields["year"] = self.year
        return fields


@dataclass(frozen=True, slots=True)
class InTextCitation:
    """A sentence of the body that cites reference entry ``entry_ordinal``."""

    entry_ordinal: int
    char_start: int
    char_end: int
    marker: str


@dataclass(frozen=True, slots=True)
class CandidatePaper:
    paper_id: UUID
    title: str
    dois: frozenset[str] = frozenset()
    arxiv_ids: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Resolution:
    paper_id: UUID
    by: str
    detail: str

    def as_json(self) -> dict[str, str]:
        return {"by": self.by, "detail": self.detail, "reader": READER_VERSION}


# --------------------------------------------------------------------------- entries
def reference_ranges(document: ParsedDocument) -> list[tuple[int, int]]:
    return [
        (section.text_start, section.text_end)
        for section in document.sections
        if section.kind is SectionKind.REFERENCES and section.text_end > section.text_start
    ]


def read_references(document: ParsedDocument) -> list[ReferenceEntry]:
    """The entries of every reference section, in order. Empty when there is none."""
    entries: list[ReferenceEntry] = []
    for start, end in reference_ranges(document):
        lines = [
            line
            for line in document.lines
            if line.start >= start
            and line.end <= end
            and document.text[line.start : line.end].strip()
        ]
        heading = document.section_at(start)
        if lines and heading and heading.heading and _same(document, lines[0], heading.heading):
            lines = lines[1:]
        for first, last, label, number in _split(document, lines):
            if len(entries) >= MAX_ENTRIES:
                return entries
            entries.append(_entry(document, len(entries) + 1, first, last, label, number))
    return entries


def _same(document: ParsedDocument, line: TextLine, heading: str) -> bool:
    return normalize_text(document.text[line.start : line.end]) == normalize_text(heading)


def _split(
    document: ParsedDocument, lines: Sequence[TextLine]
) -> Iterator[tuple[int, int, str | None, int | None]]:
    """(start, end, label, number) of each entry."""
    texts = [document.text[line.start : line.end] for line in lines]
    bracketed = [bool(_BRACKET_LABEL.match(text)) for text in texts]
    if any(bracketed):
        yield from _labelled(lines, texts, _BRACKET_LABEL, bracket=True)
        return
    if _numbered_in_sequence(texts):
        yield from _labelled(lines, texts, _DOTTED_LABEL, bracket=False)
        return
    yield from _hanging(lines, texts)


def _numbered_in_sequence(texts: Sequence[str]) -> bool:
    expected = 1
    for text in texts:
        match = _DOTTED_LABEL.match(text)
        if match and int(match.group(1)) == expected:
            expected += 1
    return expected > 2


def _labelled(
    lines: Sequence[TextLine], texts: Sequence[str], pattern: re.Pattern[str], *, bracket: bool
) -> Iterator[tuple[int, int, str | None, int | None]]:
    current: tuple[int, int, str, int] | None = None
    expected = 1
    for line, text in zip(lines, texts, strict=True):
        match = pattern.match(text)
        number = int(match.group(1)) if match else None
        # Numbered entries must count up, so "2023. Title" is not taken for entry 2023.
        starts = match is not None and (bracket or number == expected)
        if starts and number is not None:
            if current is not None:
                yield current
            label = f"[{number}]" if bracket else f"{number}."
            current = (line.start + match.end(), line.end, label, number)  # type: ignore[union-attr]
            expected = number + 1
        elif current is not None:
            current = (current[0], line.end, current[2], current[3])
    if current is not None:
        yield current


def _hanging(
    lines: Sequence[TextLine], texts: Sequence[str]
) -> Iterator[tuple[int, int, str | None, int | None]]:
    """Unlabelled entries: a line at the column's left margin starts an entry."""
    lefts = [line.edges[0] if line.edges else 0.0 for line in lines]
    # Looked up by bisection: a hostile file can give every line a margin of its own.
    margins = sorted({round(x, 1) for x in lefts})
    nexts = ((m, bisect_right(margins, m + 2.0)) for m in margins)
    indented = any(i < len(margins) and margins[i] - m < 40.0 for m, i in nexts)

    def margin(x: float) -> float:
        return margins[min(bisect_right(margins, x - 40.0), len(margins) - 1)]

    current: tuple[int, int] | None = None
    previous = ""
    for line, text, left in zip(lines, texts, lefts, strict=True):
        if indented:
            starts = abs(left - margin(left)) <= 1.5
        else:
            starts = current is None or (previous.rstrip().endswith(".") and text[:1].isupper())
        if starts:
            if current is not None:
                yield (*current, None, None)
            current = (line.start, line.end)
        elif current is not None:
            current = (current[0], line.end)
        previous = text
    if current is not None:
        yield (*current, None, None)


def _entry(
    document: ParsedDocument, ordinal: int, start: int, end: int, label: str | None,
    number: int | None,
) -> ReferenceEntry:  # fmt: skip
    while start < end and document.text[start].isspace():
        start += 1
    while end > start and document.text[end - 1].isspace():
        end -= 1
    text = document.text[start:end]
    flat = re.sub(r"-\s*\n\s*", "", text)
    doi = _identifier(PaperIdentifierScheme.DOI, _DOI.search(flat))
    arxiv = _identifier(PaperIdentifierScheme.ARXIV_ID, _ARXIV.search(flat))
    year = _YEAR.search(flat)
    return ReferenceEntry(
        ordinal=ordinal, label=label, number=number, char_start=start, char_end=end, text=text,
        doi=doi, arxiv_id=arxiv, year=int(year.group(1)) if year else None,
    )  # fmt: skip


def _identifier(scheme: PaperIdentifierScheme, match: re.Match[str] | None) -> str | None:
    if match is None:
        return None
    try:
        return normalize_identifier(scheme, match.group(1).rstrip(".,;)]")).value
    except DomainError:
        return None


# ------------------------------------------------------------------ in-text citations
def find_citations_in_text(
    document: ParsedDocument, entries: Sequence[ReferenceEntry]
) -> list[InTextCitation]:
    """Sentences outside the reference list that cite an entry, at most a few per entry."""
    if not entries:
        return []
    excluded = reference_ranges(document)
    sentences = [
        sentence
        for section in document.sections
        if section.kind is not SectionKind.REFERENCES
        for sentence in sentence_ranges(document.text, section.text_start, section.text_end)
    ]
    if not document.sections:
        sentences = list(sentence_ranges(document.text, 0, len(document.text)))
    starts = [start for start, _ in sentences]

    def sentence_of(offset: int) -> tuple[int, int] | None:
        index = bisect_right(starts, offset) - 1
        if index < 0:
            return None
        start, end = sentences[index]
        return (start, end) if start <= offset < end else None

    numbered = {entry.number: entry for entry in entries if entry.number is not None}
    found: dict[tuple[int, int], InTextCitation] = {}
    counts: dict[int, int] = {}

    def add(entry: ReferenceEntry, offset: int, marker: str) -> None:
        if any(start <= offset < end for start, end in excluded):
            return
        sentence = sentence_of(offset)
        if sentence is None or counts.get(entry.ordinal, 0) >= MAX_MENTIONS_PER_ENTRY:
            return
        key = (entry.ordinal, sentence[0])
        if key not in found:
            found[key] = InTextCitation(entry.ordinal, sentence[0], sentence[1], marker)
            counts[entry.ordinal] = counts.get(entry.ordinal, 0) + 1

    if numbered:
        for match in _NUMERIC_MARKER.finditer(document.text):
            for number in _numbers(match.group(1)):
                if number in numbered:
                    add(numbered[number], match.start(), match.group(0))
    else:
        surnames = {entry.ordinal: _leading_words(entry.text) for entry in entries}
        for match in _AUTHOR_YEAR.finditer(document.text):
            surname, year = match.group(1).lower(), int(match.group(2))
            for entry in entries:
                if entry.year == year and surname in surnames[entry.ordinal]:
                    add(entry, match.start(), match.group(0))
    return sorted(found.values(), key=lambda c: (c.entry_ordinal, c.char_start))


def _numbers(group: str) -> list[int]:
    numbers: list[int] = []
    for part in re.split(r"\s*[,;]\s*", group):
        bounds = re.split(rf"\s*[{_DASH}-]\s*", part)
        if len(bounds) == 2 and bounds[0].isdigit() and bounds[1].isdigit():
            low, high = int(bounds[0]), int(bounds[1])
            if low <= high and high - low <= MAX_RANGE:
                numbers.extend(range(low, high + 1))
        elif part.isdigit():
            numbers.append(int(part))
    return numbers


def _leading_words(text: str) -> set[str]:
    """Lower-case words of the author part of an entry (its first 80 characters)."""
    return set(re.findall(rf"[a-z'{_APOSTROPHE}\-]{{2,}}", text[:80].lower()))


# ------------------------------------------------------------------------- resolution
def _words(value: str) -> str:
    return " ".join(_WORD.findall(normalize_text(value).lower()))


def resolve_entry(entry: ReferenceEntry, candidates: Sequence[CandidatePaper]) -> Resolution | None:
    """The workspace paper an entry cites, or None when no candidate is clearly it."""
    if entry.doi:
        for candidate in candidates:
            if entry.doi in candidate.dois:
                return Resolution(candidate.paper_id, "doi", entry.doi)
    if entry.arxiv_id:
        for candidate in candidates:
            if entry.arxiv_id in candidate.arxiv_ids:
                return Resolution(candidate.paper_id, "arxiv_id", entry.arxiv_id)
    text = f" {_words(entry.text)} "
    matches = [
        candidate
        for candidate in candidates
        if _specific(candidate.title) and f" {_words(candidate.title)} " in text
    ]
    # Two papers whose titles both appear are ambiguous; the longer title is more specific.
    matches.sort(key=lambda candidate: len(_words(candidate.title)), reverse=True)
    if len(matches) == 1 or (
        len(matches) > 1 and len(_words(matches[0].title)) > len(_words(matches[1].title))
    ):
        return Resolution(matches[0].paper_id, "title", matches[0].title)
    return None


def _specific(title: str) -> bool:
    words = _words(title)
    return len(words) >= MIN_TITLE_CHARACTERS and len(words.split()) >= MIN_TITLE_WORDS


def candidates_from(
    papers: Mapping[UUID, str], identifiers: Mapping[UUID, Sequence[tuple[str, str]]]
) -> list[CandidatePaper]:
    """Candidates from paper titles and their (scheme, value) identifiers."""
    return [
        CandidatePaper(
            paper_id=paper_id,
            title=title,
            dois=frozenset(v for s, v in identifiers.get(paper_id, ()) if s == "doi"),
            arxiv_ids=frozenset(v for s, v in identifiers.get(paper_id, ()) if s == "arxiv_id"),
        )
        for paper_id, title in papers.items()
    ]
