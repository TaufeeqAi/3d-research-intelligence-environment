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
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from app.domain.common.errors import InvalidInputError
from app.domain.library.models import BoundingBox
from app.domain.vocabulary import SectionKind

FORMAT_NAME = "research.parsed-document"
FORMAT_VERSION = 1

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

    def cell(self, row: int, column: int) -> ParsedCell | None:
        for cell in self.cells:
            if (
                cell.row <= row < cell.row + cell.row_span
                and cell.column <= column < cell.column + cell.col_span
            ):
                return cell
        return None

    @property
    def header_rows(self) -> int:
        return max((c.row + c.row_span for c in self.cells if c.is_header), default=0)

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

    def table(self, ordinal: int) -> ParsedTable | None:
        return next((t for t in self.tables if t.ordinal == ordinal), None)

    def context(self, start: int, end: int, radius: int = 600) -> str:
        """Text around a range, for a reader or a verifier that needs the surroundings."""
        return self.text[max(start - radius, 0) : min(end + radius, len(self.text))]

    # ------------------------------------------------------------ serialization
    def to_json(self) -> dict[str, Any]:
        return {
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
        )

    def encode(self) -> bytes:
        """Canonical, compressed bytes. The same document always encodes to the same bytes."""
        raw = json.dumps(self.to_json(), ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return gzip.compress(raw.encode("utf-8"), mtime=0)

    @classmethod
    def decode(cls, blob: bytes) -> ParsedDocument:
        try:
            data = json.loads(gzip.decompress(blob))
        except (OSError, ValueError) as error:
            raise InvalidInputError("the stored parse output is unreadable") from error
        return cls.from_json(data)


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def joined(parts: Iterable[str]) -> str:
    return " ".join(part for part in parts if part)
