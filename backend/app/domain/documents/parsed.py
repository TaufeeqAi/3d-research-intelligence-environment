"""The output of a parser: the text layer of one document with its geometry.

A parsed document is stored once per parse run as an immutable artifact. Evidence spans point
into it: character offsets index :attr:`ParsedDocument.text`, which is the whole document's text
in reading order, and every character offset maps back to a page and a position on that page.
That mapping is what makes a quotation checkable (locator rule R3) and highlightable (R4).

Coordinates are PDF points with the origin at the top-left of the page.
"""

import bisect
import gzip
import hashlib
import json
import math
import zlib
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any

from app.domain.common.characters import has_forbidden_characters
from app.domain.common.errors import InvalidInputError
from app.domain.library.models import BoundingBox
from app.domain.vocabulary import SectionKind

FORMAT_NAME = "research.parsed-document"
FORMAT_VERSION = 1

# Decompressed size of a stored parse output, far above that of the longest paper the parser
# accepts. A few kilobytes of gzip can hold gigabytes.
MAX_DECODED_BYTES = 512 * 1024 * 1024
# Cells one table may cover, counting the rows and columns its cells span.
MAX_TABLE_AREA = 100_000

type Box = tuple[float, float, float, float]


def _box(value: Sequence[float]) -> Box:
    x0, y0, x1, y1 = (float(v) for v in value)
    return (x0, y0, x1, y1)


@dataclass(frozen=True, slots=True)
class PageInfo:
    number: int
    width: float
    height: float
    text_start: int
    text_end: int


@dataclass(frozen=True, slots=True)
class TextLine:
    """One line of text: its character range, and the x position of every character edge.

    ``edges`` has one more entry than the line has characters: character ``i`` of the line
    spans ``edges[i]`` to ``edges[i + 1]`` horizontally, between ``top`` and ``bottom``.
    """

    page: int
    start: int
    end: int
    top: float
    bottom: float
    edges: tuple[float, ...]

    def box(self, start: int, end: int) -> BoundingBox | None:
        """The rectangle covering characters ``start..end`` (document offsets) of this line."""
        lo, hi = max(start, self.start), min(end, self.end)
        if lo >= hi:
            return None
        x0 = self.edges[lo - self.start]
        x1 = self.edges[hi - self.start]
        if x1 <= x0:
            return None
        return BoundingBox(
            self.page, round(x0, 2), round(self.top, 2), round(x1, 2), round(self.bottom, 2)
        )


@dataclass(frozen=True, slots=True)
class ParsedSection:
    ordinal: int
    heading: str | None
    level: int
    kind: SectionKind
    page_start: int
    page_end: int
    text_start: int
    text_end: int
    parent_ordinal: int | None = None


@dataclass(frozen=True, slots=True)
class ParsedCell:
    row: int
    column: int
    text: str
    row_span: int = 1
    col_span: int = 1
    is_header: bool = False
    box: Box | None = None


@dataclass(frozen=True, slots=True)
class ParsedTable:
    ordinal: int
    label: str | None
    caption: str | None
    page: int
    box: Box | None
    cells: tuple[ParsedCell, ...]
    caption_start: int | None = None
    caption_end: int | None = None
    # Which cell covers each place, so that reading a table takes time in proportion to its size.
    _grid: Mapping[tuple[int, int], ParsedCell] = field(
        default_factory=dict, compare=False, repr=False
    )
    _header_rows: int = field(default=0, compare=False, repr=False)

    def __post_init__(self) -> None:
        area = sum(max(c.row_span, 0) * max(c.col_span, 0) for c in self.cells)
        if area > MAX_TABLE_AREA:
            raise InvalidInputError("the table is too large")
        grid: dict[tuple[int, int], ParsedCell] = {}
        for cell in self.cells:
            for row in range(cell.row, cell.row + cell.row_span):
                for column in range(cell.column, cell.column + cell.col_span):
                    grid.setdefault((row, column), cell)
        object.__setattr__(self, "_grid", grid)
        headers = max((c.row + c.row_span for c in self.cells if c.is_header), default=0)
        object.__setattr__(self, "_header_rows", headers)

    def cell(self, row: int, column: int) -> ParsedCell | None:
        return self._grid.get((row, column))

    @property
    def header_rows(self) -> int:
        return self._header_rows

    def header_path(self, cell: ParsedCell) -> list[str]:
        """Column headers above the cell, then the row label, as the reader sees them."""
        path = [
            header.text
            for row in range(self.header_rows)
            if (header := self.cell(row, cell.column)) is not None and header.text
        ]
        if cell.column > 0 and (label := self.cell(cell.row, 0)) is not None and label.text:
            path.append(label.text)
        return list(dict.fromkeys(path))


@dataclass(frozen=True, slots=True)
class ParsedFigure:
    ordinal: int
    label: str | None
    caption: str | None
    page: int
    box: Box | None
    caption_start: int | None = None
    caption_end: int | None = None


class HiddenReason(StrEnum):
    """Why a reader cannot see a piece of text."""

    INVISIBLE = "invisible"  # drawn in the mode that paints nothing
    TRANSPARENT = "transparent"
    SAME_COLOUR = "same_colour"  # as what is behind it
    TOO_SMALL = "too_small"
    OFF_PAGE = "off_page"  # outside the page, or outside the area it is clipped to
    COVERED = "covered"  # by an image or a filled shape drawn over it
    SWITCHED_OFF = "switched_off"  # on a layer that viewers do not show


@dataclass(frozen=True, slots=True)
class HiddenText:
    """Text the file contains but a reader cannot see. It is left out of the text layer, so it
    is never quoted, searched or sent to a model; what remains is this note of it."""

    page: int
    reason: HiddenReason
    characters: int


@dataclass(frozen=True, slots=True)
class DocumentMetadata:
    title: str | None = None
    authors: tuple[str, ...] = ()
    doi: str | None = None
    arxiv_id: str | None = None


@dataclass(frozen=True, slots=True)
class ParsedDocument:
    parser_name: str
    parser_version: str
    text: str
    pages: tuple[PageInfo, ...]
    lines: tuple[TextLine, ...]
    sections: tuple[ParsedSection, ...] = ()
    tables: tuple[ParsedTable, ...] = ()
    figures: tuple[ParsedFigure, ...] = ()
    metadata: DocumentMetadata = field(default_factory=DocumentMetadata)
    hidden_text: tuple[HiddenText, ...] = ()
    # Character ranges that lie invisibly over a picture of the page, as in a scan with
    # recognized text. The reader sees the picture, which may say something else.
    text_over_images: tuple[tuple[int, int], ...] = ()
    _line_starts: tuple[int, ...] = field(default=(), compare=False, repr=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "_line_starts", tuple(line.start for line in self.lines))

    # ------------------------------------------------------------------ geometry
    @property
    def page_count(self) -> int:
        return len(self.pages)

    def page(self, number: int) -> PageInfo | None:
        if 1 <= number <= len(self.pages):
            return self.pages[number - 1]
        return None

    def page_at(self, offset: int) -> int:
        """The page that holds the character at ``offset``."""
        starts = [page.text_start for page in self.pages]
        index = bisect.bisect_right(starts, offset) - 1
        return self.pages[max(index, 0)].number

    def boxes(self, start: int, end: int) -> list[BoundingBox]:
        """Highlight rectangles for the characters ``start..end``, one per line touched."""
        index = max(bisect.bisect_right(self._line_starts, start) - 1, 0)
        boxes: list[BoundingBox] = []
        for line in self.lines[index:]:
            if line.start >= end:
                break
            box = line.box(start, end)
            if box is not None:
                boxes.append(box)
        return boxes

    def section_at(self, offset: int) -> ParsedSection | None:
        """The innermost section containing ``offset``."""
        found: ParsedSection | None = None
        for section in self.sections:
            if section.text_start <= offset < section.text_end and (
                found is None or section.level >= found.level
            ):
                found = section
        return found

    def is_over_image(self, start: int, end: int) -> bool:
        """Whether part of a range is text the reader sees only as a picture."""
        index = bisect.bisect_right(self.text_over_images, (start, len(self.text) + 1)) - 1
        return any(a < end and start < b for a, b in self.text_over_images[max(index, 0) :][:2])

    def table(self, ordinal: int) -> ParsedTable | None:
        return next((t for t in self.tables if t.ordinal == ordinal), None)

    def context(self, start: int, end: int, radius: int = 600) -> str:
        """Text around a range, for a reader or a verifier that needs the surroundings."""
        return self.text[max(start - radius, 0) : min(end + radius, len(self.text))]

    # ------------------------------------------------------------ serialization
    def to_json(self) -> dict[str, Any]:
        notes: dict[str, Any] = {}
        if self.hidden_text:
            notes["hidden_text"] = [
                [h.page, h.reason.value, h.characters] for h in self.hidden_text
            ]
        if self.text_over_images:
            notes["text_over_images"] = [list(span) for span in self.text_over_images]
        return {
            **notes,
            "format": FORMAT_NAME,
            "format_version": FORMAT_VERSION,
            "parser": {"name": self.parser_name, "version": self.parser_version},
            "metadata": {
                "title": self.metadata.title,
                "authors": list(self.metadata.authors),
                "doi": self.metadata.doi,
                "arxiv_id": self.metadata.arxiv_id,
            },
            "text": self.text,
            "pages": [[p.number, p.width, p.height, p.text_start, p.text_end] for p in self.pages],
            "lines": [
                [ln.page, ln.start, ln.end, ln.top, ln.bottom, list(ln.edges)] for ln in self.lines
            ],
            "sections": [
                {
                    "ordinal": s.ordinal,
                    "heading": s.heading,
                    "level": s.level,
                    "kind": s.kind.value,
                    "page_start": s.page_start,
                    "page_end": s.page_end,
                    "text_start": s.text_start,
                    "text_end": s.text_end,
                    "parent_ordinal": s.parent_ordinal,
                }
                for s in self.sections
            ],
            "tables": [
                {
                    "ordinal": t.ordinal,
                    "label": t.label,
                    "caption": t.caption,
                    "page": t.page,
                    "box": list(t.box) if t.box else None,
                    "caption_start": t.caption_start,
                    "caption_end": t.caption_end,
                    "cells": [
                        {
                            "row": c.row,
                            "column": c.column,
                            "row_span": c.row_span,
                            "col_span": c.col_span,
                            "text": c.text,
                            "is_header": c.is_header,
                            "box": list(c.box) if c.box else None,
                        }
                        for c in t.cells
                    ],
                }
                for t in self.tables
            ],
            "figures": [
                {
                    "ordinal": f.ordinal,
                    "label": f.label,
                    "caption": f.caption,
                    "page": f.page,
                    "box": list(f.box) if f.box else None,
                    "caption_start": f.caption_start,
                    "caption_end": f.caption_end,
                }
                for f in self.figures
            ],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> ParsedDocument:
        if data.get("format") != FORMAT_NAME or data.get("format_version") != FORMAT_VERSION:
            raise InvalidInputError("not a parsed document in a supported format")
        metadata = data.get("metadata") or {}
        return cls(
            parser_name=data["parser"]["name"],
            parser_version=data["parser"]["version"],
            text=data["text"],
            pages=tuple(
                PageInfo(int(n), float(w), float(h), int(s), int(e))
                for n, w, h, s, e in data["pages"]
            ),
            lines=tuple(
                TextLine(int(p), int(s), int(e), float(t), float(b), tuple(map(float, edges)))
                for p, s, e, t, b, edges in data["lines"]
            ),
            sections=tuple(
                ParsedSection(
                    ordinal=s["ordinal"],
                    heading=s["heading"],
                    level=s["level"],
                    kind=SectionKind(s["kind"]),
                    page_start=s["page_start"],
                    page_end=s["page_end"],
                    text_start=s["text_start"],
                    text_end=s["text_end"],
                    parent_ordinal=s.get("parent_ordinal"),
                )
                for s in data.get("sections", [])
            ),
            tables=tuple(
                ParsedTable(
                    ordinal=t["ordinal"],
                    label=t["label"],
                    caption=t["caption"],
                    page=t["page"],
                    box=_box(t["box"]) if t.get("box") else None,
                    caption_start=t.get("caption_start"),
                    caption_end=t.get("caption_end"),
                    cells=tuple(
                        ParsedCell(
                            row=c["row"],
                            column=c["column"],
                            row_span=c.get("row_span", 1),
                            col_span=c.get("col_span", 1),
                            text=c["text"],
                            is_header=c.get("is_header", False),
                            box=_box(c["box"]) if c.get("box") else None,
                        )
                        for c in t["cells"]
                    ),
                )
                for t in data.get("tables", [])
            ),
            figures=tuple(
                ParsedFigure(
                    ordinal=f["ordinal"],
                    label=f["label"],
                    caption=f["caption"],
                    page=f["page"],
                    box=_box(f["box"]) if f.get("box") else None,
                    caption_start=f.get("caption_start"),
                    caption_end=f.get("caption_end"),
                )
                for f in data.get("figures", [])
            ),
            metadata=DocumentMetadata(
                title=metadata.get("title"),
                authors=tuple(metadata.get("authors") or ()),
                doi=metadata.get("doi"),
                arxiv_id=metadata.get("arxiv_id"),
            ),
            hidden_text=tuple(
                HiddenText(int(page), HiddenReason(reason), int(characters))
                for page, reason, characters in data.get("hidden_text", [])
            ),
            text_over_images=tuple((int(a), int(b)) for a, b in data.get("text_over_images", [])),
        )

    def encode(self) -> bytes:
        """Canonical, compressed bytes. The same document always encodes to the same bytes."""
        raw = json.dumps(self.to_json(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return gzip.compress(raw.encode("utf-8"), mtime=0)

    @classmethod
    def decode(cls, blob: bytes, *, max_bytes: int = MAX_DECODED_BYTES) -> ParsedDocument:
        try:
            data = json.loads(_decompressed(blob, max_bytes))
        except (OSError, EOFError, ValueError, zlib.error) as error:
            raise InvalidInputError("the stored parse output is unreadable") from error
        return cls.from_json(data)

    @classmethod
    def decode_untrusted(cls, blob: bytes, *, max_bytes: int) -> ParsedDocument:
        """Decode the output of a process that has read a hostile file and may do its bidding.

        Whatever that process wrote, the result is a document whose parts fit together, or an
        InvalidInputError.
        """
        try:
            document = cls.decode(blob, max_bytes=max_bytes)
            problem = _inconsistency(document)
        except InvalidInputError:
            raise
        except (
            KeyError,
            TypeError,
            ValueError,
            AttributeError,
            OverflowError,
            RecursionError,
        ) as error:
            raise InvalidInputError("the parse output has the wrong shape") from error
        if problem is not None:
            raise InvalidInputError(f"the parse output is inconsistent: {problem}")
        return document


def _decompressed(blob: bytes, limit: int) -> bytes:
    """Decompress no more than ``limit`` bytes, however many the data would become."""
    inflater = zlib.decompressobj(wbits=31)  # 31: gzip, with its header and checksum
    data = inflater.decompress(blob, limit)
    if not inflater.eof:
        raise InvalidInputError("the parse output is cut short or too large")
    return data


def _inconsistency(document: ParsedDocument) -> str | None:
    """The first way in which the parts of a document do not fit together."""
    size = len(document.text)

    def within(start: int | None, end: int | None) -> bool:
        if start is None and end is None:
            return True
        return start is not None and end is not None and 0 <= start <= end <= size

    def placed(box: Box | None) -> bool:
        return box is None or all(math.isfinite(value) for value in box)

    metadata = document.metadata
    names = [metadata.title, *metadata.authors, metadata.doi, metadata.arxiv_id]
    labels = [text for t in document.tables for text in (t.label, t.caption)]
    labels += [text for f in document.figures for text in (f.label, f.caption)]
    labels += [s.heading for s in document.sections]
    cells = [cell for table in document.tables for cell in table.cells]
    texts = [document.text, *names, *labels, *(cell.text for cell in cells)]
    if not all(text is None or isinstance(text, str) for text in texts):
        return "a text is not text"
    if any(text and has_forbidden_characters(text) for text in texts):
        return "a text has characters that cannot be stored"

    if not document.pages:
        return "it has no pages"
    position = 0
    for number, page in enumerate(document.pages, start=1):
        if page.number != number or page.text_start != position or page.text_end < position:
            return "its pages are out of order"
        if not (math.isfinite(page.width) and math.isfinite(page.height)):
            return "a page has no size"
        position = page.text_end
    if position != size:
        return "its pages do not cover its text"

    position = 0
    for line in document.lines:
        if not position <= line.start <= line.end <= size or document.page(line.page) is None:
            return "a line is out of place"
        if len(line.edges) != line.end - line.start + 1:
            return "a line has the wrong number of positions"
        if not all(map(math.isfinite, (line.top, line.bottom, *line.edges))):
            return "a line has no position"
        position = line.end

    ordinals = [section.ordinal for section in document.sections]
    if ordinals != list(range(len(ordinals))):
        return "its sections are out of order"
    for section in document.sections:
        parent = section.parent_ordinal
        if not within(section.text_start, section.text_end) or section.level < 1:
            return "a section is out of place"
        if parent is not None and not 0 <= parent < section.ordinal:
            return "a section has a false parent"
    placed_items: list[ParsedTable | ParsedFigure] = [*document.tables, *document.figures]
    for item in placed_items:
        if document.page(item.page) is None or not placed(item.box):
            return "a table or figure is out of place"
        if not within(item.caption_start, item.caption_end):
            return "a caption is out of place"
    for cell in cells:
        if min(cell.row, cell.column) < 0 or min(cell.row_span, cell.col_span) < 1:
            return "a table cell is out of place"
        if not placed(cell.box):
            return "a table cell has no position"
    position = 0
    for start, end in document.text_over_images:
        if not position <= start <= end <= size:
            return "a note on the text is out of place"
        position = end
    return None


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def joined(parts: Iterable[str]) -> str:
    return " ".join(part for part in parts if part)
