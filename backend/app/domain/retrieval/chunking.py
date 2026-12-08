"""Cutting a parsed document into retrieval units.

Text chunks are exact slices of the parse run's text layer: a chunk's text is
``document.text[char_start:char_end]``, so anything quoted from a chunk can be located again in
the paper (locator rule R3). Chunks never cross a section boundary, and consecutive chunks of a
section share their last sentence so a statement cut at a boundary is still found whole.

A table becomes its own chunk, one line per row with the column headers repeated next to the
values, because the text layer of a table is a column of loose numbers that no query matches.
"""

import itertools
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

from app.domain.documents.parsed import ParsedDocument, ParsedSection, ParsedTable
from app.domain.documents.sentences import sentence_ranges
from app.domain.library.models import CellRef
from app.domain.vocabulary import ChunkType, SectionKind

CHUNKER_NAME = "section-sentence"
CHUNKER_VERSION = "1"

# Reference lists and acknowledgements are not evidence for research questions; citation
# lineage is answered from the citation records, not from retrieved reference entries.
SKIPPED_SECTIONS = frozenset({SectionKind.REFERENCES, SectionKind.ACKNOWLEDGEMENTS})
_MIN_VISIBLE_CHARACTERS = 20


@dataclass(frozen=True, slots=True)
class ChunkingSettings:
    target_characters: int = 1200
    max_characters: int = 1800
    overlap_characters: int = 240

    @property
    def version(self) -> str:
        """Identifies the chunker and its settings; a change makes a new set of chunks."""
        return (
            f"{CHUNKER_NAME}-{CHUNKER_VERSION}:{self.target_characters}:"
            f"{self.max_characters}:{self.overlap_characters}"
        )


@dataclass(frozen=True, slots=True)
class ChunkDraft:
    ordinal: int
    chunk_type: ChunkType
    text: str
    page_start: int
    page_end: int
    char_start: int | None = None
    char_end: int | None = None
    section_ordinal: int | None = None
    section_kind: SectionKind | None = None
    heading: str | None = None
    table_ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class TableLine:
    """One line of a table chunk and the cells it was written from."""

    text: str
    row: int | None
    cells: tuple[CellRef, ...] = ()


def table_lines(table: ParsedTable) -> list[TableLine]:
    """The table as text: its caption, then one line per data row.

    A value is written as ``header: value`` so that a row can be read, and matched, alone.
    """
    lines: list[TableLine] = []
    title = table.caption or table.label
    if title:
        lines.append(TableLine(title.strip(), None))
    header_rows = table.header_rows
    rows = sorted({cell.row for cell in table.cells if cell.row >= header_rows})
    columns = sorted({cell.column for cell in table.cells})
    for row in rows:
        parts: list[str] = []
        refs: list[CellRef] = []
        for column in columns:
            cell = table.cell(row, column)
            if cell is None or not cell.text.strip() or (cell.row, cell.column) != (row, column):
                continue
            headers = [
                header.text.strip()
                for header_row in range(header_rows)
                if (header := table.cell(header_row, column)) is not None and header.text.strip()
            ]
            label = " / ".join(dict.fromkeys(headers))
            value = cell.text.strip()
            parts.append(f"{label}: {value}" if label and column != columns[0] else value)
            refs.append(CellRef(row, column))
        if parts:
            lines.append(TableLine(" | ".join(parts), row, tuple(refs)))
    return lines


def _segments(document: ParsedDocument) -> Iterator[tuple[int, int, ParsedSection | None]]:
    """Stretches of text that belong to one innermost section."""
    if not document.sections:
        yield 0, len(document.text), None
        return
    bounds = sorted(
        {0, len(document.text)}
        | {section.text_start for section in document.sections}
        | {section.text_end for section in document.sections}
    )
    for start, end in itertools.pairwise(bounds):
        if start < end:
            yield start, end, document.section_at(start)


def _split_long(text: str, start: int, end: int, limit: int) -> Iterator[tuple[int, int]]:
    """Cut a unit that is longer than a chunk may be, at whitespace where possible."""
    while end - start > limit:
        cut = text.rfind(" ", start + limit // 2, start + limit)
        cut = start + limit if cut == -1 else cut
        yield start, cut
        start = cut
        while start < end and text[start].isspace():
            start += 1
    if start < end:
        yield start, end


def _pack(
    units: Sequence[tuple[int, int]], settings: ChunkingSettings
) -> Iterator[tuple[int, int]]:
    """Group consecutive units into ranges of about the target size, with overlap."""
    current: list[tuple[int, int]] = []
    for unit in units:
        if current and unit[1] - current[0][0] > settings.target_characters:
            yield current[0][0], current[-1][1]
            carried: list[tuple[int, int]] = []
            for previous in reversed(current[1:]):
                if unit[0] - previous[0] > settings.overlap_characters:
                    break
                carried.insert(0, previous)
            current = carried
        current.append(unit)
    if current:
        yield current[0][0], current[-1][1]


def _visible(text: str) -> int:
    return sum(1 for char in text if char.isalnum())


def chunk_document(
    document: ParsedDocument, settings: ChunkingSettings | None = None
) -> list[ChunkDraft]:
    settings = settings or ChunkingSettings()
    text = document.text
    drafts: list[ChunkDraft] = []

    for start, end, section in _segments(document):
        if section is not None and section.kind in SKIPPED_SECTIONS:
            continue
        if section is not None and section.heading is not None and start == section.text_start:
            # The heading line names the section; it is kept as metadata, not as content.
            line_end = text.find("\n", start, end)
            start = end if line_end < 0 else line_end + 1
        units = [
            piece
            for sentence in sentence_ranges(text, start, end)
            for piece in _split_long(text, *sentence, settings.max_characters)
        ]
        for chunk_start, chunk_end in _pack(units, settings):
            content = text[chunk_start:chunk_end]
            if _visible(content) < _MIN_VISIBLE_CHARACTERS:
                continue
            drafts.append(
                ChunkDraft(
                    ordinal=len(drafts),
                    chunk_type=ChunkType.TEXT,
                    text=content,
                    page_start=document.page_at(chunk_start),
                    page_end=document.page_at(chunk_end - 1),
                    char_start=chunk_start,
                    char_end=chunk_end,
                    section_ordinal=section.ordinal if section else None,
                    section_kind=section.kind if section else None,
                    heading=section.heading if section else None,
                )
            )

    for table in document.tables:
        section = (
            document.section_at(table.caption_start) if table.caption_start is not None else None
        )
        for content in _table_texts(table, settings.max_characters):
            drafts.append(
                ChunkDraft(
                    ordinal=len(drafts),
                    chunk_type=ChunkType.TABLE,
                    text=content,
                    page_start=table.page,
                    page_end=table.page,
                    section_ordinal=section.ordinal if section else None,
                    section_kind=section.kind if section else None,
                    heading=section.heading if section else None,
                    table_ordinal=table.ordinal,
                )
            )
    return drafts


def _table_texts(table: ParsedTable, limit: int) -> Iterator[str]:
    """The table's rows in groups that fit a chunk, each under the table's caption."""
    lines = table_lines(table)
    title = [line.text for line in lines if line.row is None]
    batch: list[str] = []
    size = 0
    for line in lines:
        if line.row is None:
            continue
        if batch and size + len(line.text) > limit:
            yield "\n".join([*title, *batch])
            batch, size = [], 0
        batch.append(line.text)
        size += len(line.text) + 1
    if batch:
        yield "\n".join([*title, *batch])
