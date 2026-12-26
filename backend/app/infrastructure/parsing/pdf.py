"""PDF parser built on pdfminer.six layout analysis.

It produces the text layer in reading order, with the geometry of every character, and finds the
structure a scientific paper usually has: numbered or named section headings, figure and table
captions, and table cells (from the horizontal rules that typeset tables use, or from text
alignment where there are none).

The structural parts are heuristics, and the parser is versioned so that their output can always
be traced to the code that produced it. Better parsers can replace this one behind the same port
(ADR-020); evidence never depends on the heuristics being right, because quotations are checked
against the text layer itself.

The text layer holds what a reader can see (:mod:`app.infrastructure.parsing.visibility`), and
everything that is counted here has an upper bound, so that a file made to be expensive is
refused instead of being worked on.

Never call this in the API or worker process directly on uploaded bytes: run it through
:mod:`app.infrastructure.parsing.sandbox`.
"""

import hashlib
import io
import json
import re
import statistics
import unicodedata
from collections import Counter
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

import pdfminer
from pdfminer.layout import (
    LAParams,
    LTAnno,
    LTChar,
    LTComponent,
    LTContainer,
    LTCurve,
    LTFigure,
    LTImage,
    LTLine,
    LTPage,
    LTRect,
    LTTextBoxHorizontal,
    LTTextLineHorizontal,
)
from pdfminer.pdfdocument import PDFDocument, PDFPasswordIncorrect
from pdfminer.pdfinterp import PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.pdfparser import PDFParser
from pdfminer.utils import decode_text

from app.domain.common.characters import visible_text
from app.domain.documents.parsed import (
    Box,
    DocumentMetadata,
    HiddenText,
    PageInfo,
    ParsedCell,
    ParsedDocument,
    ParsedFigure,
    ParsedSection,
    ParsedTable,
    TextLine,
)
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass, SectionKind
from app.infrastructure.parsing.library_limits import BoundedDocument, bounded_library
from app.infrastructure.parsing.visibility import (
    VisibleTextDevice,
    VisibleTextInterpreter,
    layers_off,
)

PARSER_NAME = "pdfminer-layout"
PARSER_VERSION = f"1.1+pdfminer.six-{pdfminer.__version__}"

_LAPARAMS: dict[str, Any] = {
    "line_overlap": 0.5,
    "char_margin": 2.0,
    "line_margin": 0.5,
    "word_margin": 0.1,
    "boxes_flow": 0.5,
}

# More than any paper has. What is over the limit is not lost: it stays in the text layer.
_MAX_HEADINGS = 1_000
_MAX_HEADING_LEVEL = 6
_MAX_TABLES = 300
_MAX_CELLS = 5_000
_MAX_COLUMNS = 200
_MAX_FIGURES = 500
_MAX_RULES = 1_000
_MAX_AUTHORS = 1_000
_MAX_NAME_LENGTH = 200

_KNOWN_HEADINGS: tuple[tuple[re.Pattern[str], SectionKind], ...] = tuple(
    (re.compile(pattern, re.IGNORECASE), kind)
    for pattern, kind in (
        (r"^abstract$", SectionKind.ABSTRACT),
        (r"^introduction$", SectionKind.INTRODUCTION),
        (
            r"^(related work|background|prior work|previous work|related works)",
            SectionKind.RELATED_WORK,
        ),
        (r"^(limitations?|broader impact|limitations and)", SectionKind.LIMITATIONS),
        (r"^(conclusions?|summary|concluding remarks)", SectionKind.CONCLUSION),
        (r"^(references|bibliography)$", SectionKind.REFERENCES),
        (r"^acknowledge?ments?$", SectionKind.ACKNOWLEDGEMENTS),
        (r"^(appendix|appendices|supplementary)", SectionKind.APPENDIX),
        (r"^(discussion)", SectionKind.DISCUSSION),
        (r"^(results|analysis|ablation|main results)", SectionKind.RESULTS),
        (r"^(experiments?|evaluation|experimental|setup|implementation)", SectionKind.EXPERIMENTS),
        (
            r"^(method|methods|methodology|approach|model|preliminar|framework|our method)",
            SectionKind.METHOD,
        ),
    )
)
_UNNUMBERED_HEADINGS = re.compile(
    r"^(abstract|introduction|related work|background|conclusions?|references|bibliography|"
    r"acknowledge?ments?|appendix|limitations|discussion)$",
    re.IGNORECASE,
)
_NUMBERING = re.compile(r"^((?:\d+|[A-H])(?:\.\d+)*)\.?\s+(\S.*)$")
_ROMAN_NUMBERING = re.compile(r"^((?:I|II|III|IV|V|VI|VII|VIII|IX|X))\.\s+(\S.*)$")
_TABLE_CAPTION = re.compile(r"^(?:Table|TABLE|Tab\.)\s*([0-9]+|[IVXL]+)\s*[:.|]")
_FIGURE_CAPTION = re.compile(r"^(?:Figure|FIGURE|Fig\.)\s*([0-9]+)\s*[:.|]")
_INLINE_ABSTRACT = re.compile(r"^(Abstract|ABSTRACT)\s*[—–\-:.]?\s+\S")
_DOI = re.compile(r"\b(10\.\d{4,9}/[^\s\"<>]+[^\s\"<>.,;)\]])")
_ARXIV = re.compile(r"arXiv:\s*(\d{4}\.\d{4,5})(v\d+)?", re.IGNORECASE)
_NUMERIC = re.compile(r"^[\s(]*[-+−]?\d[\d.,]*\s*(%|±\s*[\d.]+)?[)*†‡]*$")


@dataclass(frozen=True, slots=True)
class ParserLimits:
    max_pages: int = 300
    # Counted after compatibility normalization, which makes eighteen letters of one ligature.
    max_characters: int = 2_000_000
    max_page_characters: int = 100_000


@dataclass(slots=True)
class _Char:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float

    @property
    def center_y(self) -> float:
        return (self.top + self.bottom) / 2


@dataclass(slots=True)
class _Block:
    page: int
    start: int
    end: int
    text: str
    box: Box
    lines: int
    size: float
    bold: float
    max_line_length: int
    line_sizes: tuple[float, ...] = ()


@dataclass(slots=True)
class _Page:
    number: int
    width: float
    height: float
    blocks: list[_Block] = field(default_factory=list)
    chars: list[_Char] = field(default_factory=list)
    rules: list[Box] = field(default_factory=list)
    graphics: list[Box] = field(default_factory=list)
    expanded: int = 0  # characters after compatibility normalization


def _is_bold(fontname: str) -> bool:
    name = fontname.lower()
    # LaTeX fonts name bold faces CMBX/SFBX; Type 1 foundries use Bold, Medi(um), Demi, Black.
    return any(
        mark in name
        for mark in ("bold", "black", "heavy", "semibold", "medi", "demi", "cmbx", "sfbx", ",b")
    )


class PdfLayoutParser:
    def __init__(self, limits: ParserLimits | None = None) -> None:
        self._limits = limits or ParserLimits()

    @property
    def name(self) -> str:
        return PARSER_NAME

    @property
    def version(self) -> str:
        return PARSER_VERSION

    @property
    def config_hash(self) -> str:
        config = {"laparams": _LAPARAMS, "limits": asdict(self._limits)}
        canonical = json.dumps(config, sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(canonical.encode()).hexdigest()

    # ------------------------------------------------------------------ entry point
    def parse(self, data: bytes) -> ParsedDocument:
        with bounded_library():
            return self._parse(data)

    def _parse(self, data: bytes) -> ParsedDocument:
        if not data.lstrip()[:5].startswith(b"%PDF-") and b"%PDF-" not in data[:1024]:
            raise IngestionFailure(FailureClass.INVALID_INPUT, "the file is not a PDF")
        try:
            document = BoundedDocument(PDFParser(io.BytesIO(data)))
            switched_off = layers_off(document)
        except PDFPasswordIncorrect as error:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF is encrypted and needs a password"
            ) from error
        except IngestionFailure, MemoryError, RecursionError:
            raise
        except Exception as error:
            # A malformed file can make the library fail in any way; none of them is our fault.
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF is malformed and cannot be read"
            ) from error
        if not document.is_extractable:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT, "the PDF does not permit text extraction"
            )

        pages: list[_Page] = []
        resources = PDFResourceManager(caching=True)
        limits = self._limits
        device = VisibleTextDevice(
            resources,
            LAParams(**_LAPARAMS),
            max_characters=limits.max_characters,
            max_page_characters=limits.max_page_characters,
        )
        interpreter = VisibleTextInterpreter(resources, device, switched_off)
        builder = _TextBuilder()
        expanded = 0
        try:
            for number, page in enumerate(PDFPage.create_pages(document), start=1):
                if number > limits.max_pages:
                    raise IngestionFailure(
                        FailureClass.INVALID_INPUT,
                        f"the PDF has more than {limits.max_pages} pages",
                    )
                interpreter.process_page(page)
                pages.append(builder.add_page(number, device.get_result(), device.over_image))
                expanded += pages[-1].expanded
                if expanded > limits.max_characters:
                    raise IngestionFailure(
                        FailureClass.INVALID_INPUT, "the PDF has too much text to process"
                    )
        except IngestionFailure, MemoryError, RecursionError:
            raise
        except Exception as error:
            raise IngestionFailure(
                FailureClass.PARSER_ERROR,
                f"page {len(pages) + 1} of the PDF cannot be read ({type(error).__name__})",
            ) from error
        if not pages:
            raise IngestionFailure(FailureClass.INVALID_INPUT, "the PDF has no pages")
        hidden = tuple(
            HiddenText(page, reason, count)
            for (page, reason), count in sorted(device.hidden.items())
            if count
        )
        if not builder.text.strip():
            if hidden:
                raise IngestionFailure(
                    FailureClass.INVALID_INPUT, "the PDF has no text that a reader can see"
                )
            raise IngestionFailure(
                FailureClass.INVALID_INPUT,
                "the PDF has no text layer (a scanned document needs OCR, which is not supported)",
            )

        body_size = _body_size(pages)
        sections = _sections(pages, builder, body_size)
        figures = _figures(pages)
        tables = _tables(pages)
        metadata = _metadata(document, pages, body_size)
        return ParsedDocument(
            parser_name=PARSER_NAME,
            parser_version=PARSER_VERSION,
            text=builder.text,
            pages=tuple(builder.pages),
            lines=tuple(builder.lines),
            sections=tuple(sections),
            tables=tuple(tables),
            figures=tuple(figures),
            metadata=metadata,
            hidden_text=hidden,
            text_over_images=tuple(builder.over_images),
        )


# ---------------------------------------------------------------------- text layer
class _TextBuilder:
    def __init__(self) -> None:
        self._parts: list[str] = []
        self._length = 0
        self.lines: list[TextLine] = []
        self.pages: list[PageInfo] = []
        self.over_images: list[tuple[int, int]] = []

    @property
    def text(self) -> str:
        return "".join(self._parts)

    def _append(self, value: str) -> None:
        self._parts.append(value)
        self._length += len(value)

    def _mark_over_image(self, start: int, end: int) -> None:
        """Note a range, joined to the one before it when only a line break separates them."""
        if self.over_images and start - self.over_images[-1][1] <= 2:
            start = self.over_images.pop()[0]
        self.over_images.append((start, end))

    def add_page(self, number: int, layout: LTPage, over_image: set[int]) -> _Page:
        """Add the text of a page. ``over_image`` has the ids of the characters that lie
        invisibly over a picture."""
        x_origin, y_top = layout.x0, layout.y1
        page = _Page(number, round(layout.width, 2), round(layout.height, 2))
        start = self._length

        def box_of(item: LTComponent) -> Box:
            return (
                round(item.x0 - x_origin, 2),
                round(y_top - item.y1, 2),
                round(item.x1 - x_origin, 2),
                round(y_top - item.y0, 2),
            )

        for item in layout:
            if isinstance(item, LTTextBoxHorizontal):
                block = self._add_block(page, item, box_of, over_image)
                if block is not None:
                    page.blocks.append(block)
            elif isinstance(item, (LTLine, LTRect)):
                x0, top, x1, bottom = box_of(item)
                if bottom - top <= 2.0 and x1 - x0 >= 20:
                    # A page with thousands of long lines is a drawing, not a table.
                    if len(page.rules) < _MAX_RULES:
                        page.rules.append((x0, top, x1, bottom))
                elif bottom - top > 20 and x1 - x0 > 20:
                    page.graphics.append((x0, top, x1, bottom))
            elif isinstance(item, (LTFigure, LTImage, LTCurve)):
                x0, top, x1, bottom = box_of(item)
                if bottom - top > 10 and x1 - x0 > 10:
                    page.graphics.append((x0, top, x1, bottom))
                if isinstance(item, LTFigure):
                    page.chars.extend(_chars_in(item, box_of))
        self._append("\n")
        self.pages.append(PageInfo(number, page.width, page.height, start, self._length))
        return page

    def _add_block(
        self, page: _Page, box: LTTextBoxHorizontal, box_of: Any, over_image: set[int]
    ) -> _Block | None:
        start = self._length
        sizes: list[float] = []
        bold = 0
        lines = 0
        longest = 0
        line_texts: list[str] = []
        line_sizes: list[float] = []
        for line in box:
            if not isinstance(line, LTTextLineHorizontal):
                continue
            line_start = self._length
            edges: list[float] = []
            pieces: list[str] = []
            char_sizes: list[float] = []
            last_x = None
            top = bottom = None
            marked = False
            for obj in line:
                if isinstance(obj, LTChar):
                    text = _shown(obj)
                    if not text:
                        continue
                    marked = marked or id(obj) in over_image
                    page.expanded += len(unicodedata.normalize("NFKC", text))
                    x0, ctop, x1, cbottom = box_of(obj)
                    step = (x1 - x0) / len(text)
                    for index, char in enumerate(text):
                        pieces.append(char)
                        edges.append(x0 + step * index)
                    last_x = x1
                    top = ctop if top is None else min(top, ctop)
                    bottom = cbottom if bottom is None else max(bottom, cbottom)
                    sizes.append(round(obj.size, 1))
                    char_sizes.append(obj.size)
                    bold += _is_bold(obj.fontname)
                    page.chars.append(_Char(text, x0, x1, ctop, cbottom, obj.size))
                elif isinstance(obj, LTAnno):
                    text = obj.get_text()
                    if text == "\n" or last_x is None:
                        continue
                    pieces.append(" ")
                    edges.append(last_x)
            # Trailing spaces carry no geometry worth keeping.
            while pieces and pieces[-1] == " ":
                pieces.pop()
                edges.pop()
            if not pieces or top is None or bottom is None or last_x is None:
                continue
            edges.append(last_x)
            line_text = "".join(pieces)
            self._append(line_text)
            self.lines.append(
                TextLine(page.number, line_start, self._length, top, bottom, tuple(edges))
            )
            if marked:
                self._mark_over_image(line_start, self._length)
            self._append("\n")
            lines += 1
            line_texts.append(line_text)
            line_sizes.append(statistics.median(char_sizes) if char_sizes else 0.0)
            longest = max(longest, len(line_text))
        if lines == 0:
            return None
        end = self._length - 1  # without the final line break
        self._append("\n")
        return _Block(
            page=page.number,
            start=start,
            end=end,
            text="\n".join(line_texts),
            box=box_of(box),
            lines=lines,
            size=statistics.median(sizes) if sizes else 0.0,
            bold=bold / max(len(sizes), 1),
            max_line_length=longest,
            line_sizes=tuple(line_sizes),
        )


def _shown(char: LTChar) -> str:
    """What the character stands for, on one line and without what a reader cannot see."""
    return visible_text(char.get_text().replace("\n", " ").replace("\t", " "))


def _chars_in(container: LTContainer[Any], box_of: Any) -> Iterator[_Char]:
    for obj in container:
        if isinstance(obj, LTChar):
            text = _shown(obj)
            if text:
                x0, top, x1, bottom = box_of(obj)
                yield _Char(text, x0, x1, top, bottom, obj.size)
        elif isinstance(obj, LTContainer):
            yield from _chars_in(obj, box_of)


def _body_size(pages: Iterable[_Page]) -> float:
    weights: Counter[float] = Counter()
    for page in pages:
        for block in page.blocks:
            weights[round(block.size * 2) / 2] += block.end - block.start
    return weights.most_common(1)[0][0] if weights else 10.0


# ---------------------------------------------------------------------- sections
@dataclass(slots=True)
class _Heading:
    block: _Block
    title: str
    level: int
    kind: SectionKind
    heading_end: int


def _classify(title: str) -> SectionKind:
    clean = title.strip().rstrip(":.")
    for pattern, kind in _KNOWN_HEADINGS:
        if pattern.search(clean):
            return kind
    return SectionKind.OTHER


def _heading(block: _Block, body_size: float) -> _Heading | None:
    """Whether a text block is a section heading. Levels of unnumbered headings are set later
    from their type size."""
    text = " ".join(block.text.split())
    if (
        block.lines > 2
        or not 2 <= len(text) <= 90
        or _TABLE_CAPTION.match(text)
        or _FIGURE_CAPTION.match(text)
    ):
        return None
    larger = block.size >= body_size + 0.9
    bold = block.bold >= 0.6
    numbered = _NUMBERING.match(text) or _ROMAN_NUMBERING.match(text)
    if numbered:
        number, title = numbered.group(1), numbered.group(2)
        # "3 shows that ..." is a sentence, not a heading: headings are short and capitalized.
        if not (larger or bold) or not title[:1].isupper() or title.endswith((".", ",")):
            return None
        if len(title.split()) > 12:
            return None
        level = min(number.count(".") + 1, _MAX_HEADING_LEVEL)
        return _Heading(block, title, level, _classify(title), block.end)
    clean = text.rstrip(":.")
    if _UNNUMBERED_HEADINGS.match(clean) and (larger or bold or text.isupper()):
        return _Heading(block, clean, 0, _classify(clean), block.end)
    if (
        (block.size >= body_size + 1.5 or (bold and larger))
        and text[:1].isupper()
        and not text.endswith((".", ",", ";"))
        and len(text.split()) <= 12
        and not re.fullmatch(r"[\d\s.,%()\-]+", text)
    ):
        return _Heading(block, clean, 0, _classify(clean), block.end)
    return None


def _without_front_matter(headings: list[_Heading]) -> list[_Heading]:
    """Drop the title and author lines: large type on page 1 before the first real heading."""
    first_real = next(
        (
            index
            for index, heading in enumerate(headings)
            if heading.level > 0
            or heading.kind in {SectionKind.ABSTRACT, SectionKind.INTRODUCTION}
            or heading.block.page > 1
        ),
        len(headings),
    )
    return headings[first_real:]


def _assign_levels(headings: list[_Heading]) -> None:
    """Unnumbered headings get their level from type size: the largest size is level 1."""
    sizes = sorted({round(h.block.size * 2) / 2 for h in headings if h.level == 0}, reverse=True)
    numbered_top = [h.block.size for h in headings if h.level == 1]
    for heading in headings:
        if heading.level != 0:
            continue
        size = round(heading.block.size * 2) / 2
        if numbered_top and size >= min(numbered_top) - 0.25:
            heading.level = 1
        else:
            heading.level = min(sizes.index(size) + 1, 3)


def _sections(pages: list[_Page], builder: _TextBuilder, body_size: float) -> list[ParsedSection]:
    headings: list[_Heading] = []
    for page in pages:
        for block in page.blocks:
            heading = _heading(block, body_size)
            if heading is not None:
                headings.append(heading)
            elif _INLINE_ABSTRACT.match(block.text) and not any(
                h.kind is SectionKind.ABSTRACT for h in headings
            ):
                headings.append(_Heading(block, "Abstract", 1, SectionKind.ABSTRACT, block.start))
    headings = _without_front_matter(headings)[:_MAX_HEADINGS]
    _assign_levels(headings)
    text_end = len(builder.text)
    page_of = _PageLookup(builder.pages)
    sections: list[ParsedSection] = []
    # Everything before the first heading (title, authors, often the abstract) is front matter.
    first_start = headings[0].block.start if headings else text_end
    ordinal = 0
    if first_start > 0 and builder.text[:first_start].strip():
        sections.append(
            ParsedSection(
                ordinal, None, 1, SectionKind.OTHER, 1, page_of(first_start - 1), 0, first_start
            )
        )
        ordinal += 1
    stack: list[tuple[int, int]] = []  # (level, ordinal)
    after_references = False
    for index, heading in enumerate(headings):
        start = heading.block.start
        end = text_end
        for following in headings[index + 1 :]:
            if following.level <= heading.level:
                end = following.block.start
                break
        kind = heading.kind
        if after_references and kind is SectionKind.OTHER and heading.level == 1:
            kind = SectionKind.APPENDIX
        if kind is SectionKind.REFERENCES:
            after_references = True
        while stack and stack[-1][0] >= heading.level:
            stack.pop()
        parent = stack[-1][1] if stack else None
        sections.append(
            ParsedSection(
                ordinal=ordinal,
                heading=heading.title,
                level=heading.level,
                kind=kind,
                page_start=heading.block.page,
                page_end=page_of(max(end - 1, start)),
                text_start=start,
                text_end=end,
                parent_ordinal=parent,
            )
        )
        stack.append((heading.level, ordinal))
        ordinal += 1
    # A subsection inherits its parent's kind when its own title says nothing.
    by_ordinal = {s.ordinal: s for s in sections}
    resolved: list[ParsedSection] = []
    for section in sections:
        kind = section.kind
        parent = section.parent_ordinal
        while kind is SectionKind.OTHER and parent is not None:
            kind = by_ordinal[parent].kind
            parent = by_ordinal[parent].parent_ordinal
        resolved.append(
            section if kind is section.kind else ParsedSection(
                section.ordinal, section.heading, section.level, kind, section.page_start,
                section.page_end, section.text_start, section.text_end, section.parent_ordinal,
            )
        )  # fmt: skip
    return resolved


class _PageLookup:
    def __init__(self, pages: list[PageInfo]) -> None:
        self._pages = pages

    def __call__(self, offset: int) -> int:
        for page in self._pages:
            if page.text_start <= offset < page.text_end:
                return page.number
        return self._pages[-1].number


# ---------------------------------------------------------------- captions, figures
def _caption_label(text: str) -> tuple[str, str] | None:
    if match := _TABLE_CAPTION.match(text):
        return "table", f"Table {match.group(1)}"
    if match := _FIGURE_CAPTION.match(text):
        return "figure", f"Figure {match.group(1)}"
    return None


def _figures(pages: list[_Page]) -> list[ParsedFigure]:
    figures: list[ParsedFigure] = []
    seen: set[str] = set()
    for page in pages:
        for block in page.blocks:
            caption = " ".join(block.text.split())
            found = _caption_label(caption)
            if found is None or found[0] != "figure" or found[1] in seen:
                continue
            if len(figures) == _MAX_FIGURES:
                return figures
            seen.add(found[1])
            figures.append(
                ParsedFigure(
                    ordinal=len(figures),
                    label=found[1],
                    caption=caption,
                    page=page.number,
                    box=_graphic_near(page, block.box),
                    caption_start=block.start,
                    caption_end=block.end,
                )
            )
    return figures


def _overlap(a0: float, a1: float, b0: float, b1: float) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _graphic_near(page: _Page, caption: Box) -> Box | None:
    """The graphic directly above the caption (figures are captioned below), if any."""
    x0, top, x1, _ = caption
    candidates = [
        g for g in page.graphics
        if g[3] <= top + 5 and top - g[3] < 60 and _overlap(g[0], g[2], x0, x1) > 0
    ]  # fmt: skip
    if not candidates:
        return None
    nearest = max(candidates, key=lambda g: g[3])
    group = [g for g in candidates if abs(g[3] - nearest[3]) < 200]
    return (
        min(g[0] for g in group), min(g[1] for g in group),
        max(g[2] for g in group), max(g[3] for g in group),
    )  # fmt: skip


# ------------------------------------------------------------------------ tables
def _tables(pages: list[_Page]) -> list[ParsedTable]:
    tables: list[ParsedTable] = []
    seen: set[str] = set()
    for page in pages:
        captions = [
            b.box for b in page.blocks if _caption_label(" ".join(b.text.split())) is not None
        ]
        groups = _rule_groups(page.rules, captions) if captions else []
        for block in page.blocks:
            caption = " ".join(block.text.split())
            found = _caption_label(caption)
            if found is None or found[0] != "table" or found[1] in seen:
                continue
            if len(tables) == _MAX_TABLES:
                return tables
            region, rules = _table_region(page, block, groups)
            if region is None:
                continue
            cells = _cells(page, region, rules, exclude=block.box)
            if not cells:
                continue
            seen.add(found[1])
            tables.append(
                ParsedTable(
                    ordinal=len(tables),
                    label=found[1],
                    caption=caption,
                    page=page.number,
                    box=region,
                    cells=tuple(cells),
                    caption_start=block.start,
                    caption_end=block.end,
                )
            )
    return tables


def _merged_rules(rules: list[Box]) -> list[Box]:
    """Join rule segments drawn at the same height (many tables draw one per column)."""
    merged: list[list[float]] = []
    for x0, top, x1, bottom in sorted(rules, key=lambda r: (round(r[1]), r[0])):
        last = merged[-1] if merged else None
        if last is not None and abs(last[1] - top) < 1.5 and x0 <= last[2] + 4:
            last[2] = max(last[2], x1)
            last[3] = max(last[3], bottom)
        else:
            merged.append([x0, top, x1, bottom])
    return [(r[0], r[1], r[2], r[3]) for r in merged]


def _rule_groups(rules: list[Box], captions: list[Box]) -> list[list[Box]]:
    """Horizontal rules that belong together: same horizontal extent, close vertically, and no
    caption between them (a caption starts another table)."""
    groups: list[list[Box]] = []
    for rule in sorted(_merged_rules(rules), key=lambda r: r[1]):
        for group in groups:
            last = group[-1]
            width = min(rule[2] - rule[0], last[2] - last[0])
            if (
                _overlap(rule[0], rule[2], last[0], last[2]) >= 0.6 * width
                and rule[1] - last[3] < 260
                and not any(
                    last[3] <= c[1]
                    and c[3] <= rule[1]
                    and _overlap(c[0], c[2], rule[0], rule[2]) > 0
                    for c in captions
                )
            ):
                group.append(rule)
                break
        else:
            groups.append([rule])
    return [group for group in groups if len(group) >= 2]


def _table_region(
    page: _Page, caption: _Block, rule_groups: Sequence[list[Box]]
) -> tuple[Box | None, list[Box]]:
    cx0, ctop, cx1, cbottom = caption.box
    best: tuple[float, list[Box]] | None = None
    for group in rule_groups:
        gx0 = min(r[0] for r in group)
        gx1 = max(r[2] for r in group)
        if _overlap(gx0, gx1, cx0, cx1) <= 0.3 * min(gx1 - gx0, cx1 - cx0):
            continue
        top, bottom = group[0][1], group[-1][3]
        if -15 <= top - cbottom < 70:  # caption above the table (it may touch the top rule)
            distance = abs(top - cbottom)
        elif 0 <= ctop - bottom < 70:  # caption below the table
            distance = ctop - bottom
        else:
            continue
        if best is None or distance < best[0]:
            best = (distance, group)
    if best is not None:
        group = best[1]
        region = (
            min(r[0] for r in group) - 2, group[0][1] - 1,
            max(r[2] for r in group) + 2, group[-1][3] + 1,
        )  # fmt: skip
        return region, group
    # No rules: take the aligned text below the caption, up to the next paragraph.
    limit = cbottom + 300
    for block in page.blocks:
        bx0, btop, bx1, _ = block.box
        if btop <= cbottom or _overlap(bx0, bx1, cx0, cx1) <= 0:
            continue
        if block.lines >= 3 and block.max_line_length > 60:
            limit = min(limit, btop - 1)
    if limit - cbottom < 15:
        return None, []
    return (cx0 - 2, cbottom + 1, cx1 + 2, limit), []


def _cells(page: _Page, region: Box, rules: list[Box], *, exclude: Box) -> list[ParsedCell]:
    x0, top, x1, bottom = region
    chars = [
        c for c in page.chars
        if x0 <= (c.x0 + c.x1) / 2 <= x1 and top <= c.center_y <= bottom
        and not (exclude[0] <= (c.x0 + c.x1) / 2 <= exclude[2]
                 and exclude[1] <= c.center_y <= exclude[3])
    ]  # fmt: skip
    if len(chars) < 2:
        return []
    rows = _rows(chars)
    groups_by_row = [_groups(row) for row in rows]
    # Column bands come from the body rows (mostly numbers), so spanning headers do not merge
    # columns. The first rule below the top one, if present, separates the header.
    header_limit = rules[1][1] if len(rules) >= 3 else None

    def is_header(index: int) -> bool:
        if header_limit is not None:
            return statistics.fmean(c.center_y for c in rows[index]) < header_limit
        return index == 0

    # Rows with a single group (a spanning label, a stray sentence) say nothing about columns.
    body = [
        groups for i, groups in enumerate(groups_by_row) if not is_header(i) and len(groups) >= 2
    ]
    if not body:
        return []
    bands = _bands([group for groups in body for group in groups])
    if not 2 <= len(bands) <= _MAX_COLUMNS:
        return []
    if sum(len(groups) for groups in groups_by_row) > _MAX_CELLS:
        return []
    cells: list[ParsedCell] = []
    for row_index, groups in enumerate(groups_by_row):
        placed: dict[int, tuple[int, list[_Group]]] = {}
        for group in groups:
            covered = [
                i for i, (b0, b1) in enumerate(bands) if _overlap(b0, b1, group.x0, group.x1) > 0
            ]
            if not covered:
                covered = [
                    min(
                        range(len(bands)),
                        key=lambda i: abs(
                            (bands[i][0] + bands[i][1]) / 2 - (group.x0 + group.x1) / 2
                        ),
                    )
                ]
            first, span = covered[0], covered[-1] - covered[0] + 1
            if first in placed:
                placed[first][1].append(group)
            else:
                placed[first] = (span, [group])
        for column, (span, members) in sorted(placed.items()):
            text = " ".join(m.text for m in members)
            cells.append(
                ParsedCell(
                    row=row_index,
                    column=column,
                    text=text,
                    col_span=span,
                    is_header=is_header(row_index),
                    box=(
                        round(min(m.x0 for m in members), 2), round(min(m.top for m in members), 2),
                        round(max(m.x1 for m in members), 2),
                        round(max(m.bottom for m in members), 2),
                    ),
                )
            )  # fmt: skip
    return cells


@dataclass(slots=True)
class _Group:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float


def _rows(chars: list[_Char]) -> list[list[_Char]]:
    ordered = sorted(chars, key=lambda c: (c.center_y, c.x0))
    height = statistics.median(c.bottom - c.top for c in ordered) or 5.0
    rows: list[list[_Char]] = []
    total = 0.0
    for char in ordered:
        if rows and abs(char.center_y - total / len(rows[-1])) <= height * 0.5:
            rows[-1].append(char)
            total += char.center_y
        else:
            rows.append([char])
            total = char.center_y
    return [sorted(row, key=lambda c: c.x0) for row in rows]


def _groups(row: list[_Char]) -> list[_Group]:
    """Split a row into cells at gaps wider than a space."""
    groups: list[_Group] = []
    words: list[str] = []
    current: list[_Char] = []

    def flush() -> None:
        if current:
            words.append("".join(c.text for c in current))
            current.clear()

    last: _Char | None = None
    members: list[_Char] = []
    for char in row:
        if last is not None:
            gap = char.x0 - last.x1
            if gap > max(char.size, last.size) * 0.9:
                flush()
                groups.append(_Group(" ".join(words), members[0].x0, last.x1,
                                     min(c.top for c in members),
                                     max(c.bottom for c in members)))  # fmt: skip
                words.clear()
                members = []
            elif gap > max(char.size, last.size) * 0.18:
                flush()
        current.append(char)
        members.append(char)
        last = char
    flush()
    if members and last is not None:
        groups.append(
            _Group(
                " ".join(words),
                members[0].x0,
                last.x1,
                min(c.top for c in members),
                max(c.bottom for c in members),
            )
        )
    return [g for g in groups if g.text.strip()]


def _bands(groups: list[_Group]) -> list[tuple[float, float]]:
    intervals = sorted((g.x0, g.x1) for g in groups)
    bands: list[list[float]] = []
    for x0, x1 in intervals:
        if bands and x0 <= bands[-1][1] + 1.0:
            bands[-1][1] = max(bands[-1][1], x1)
        else:
            bands.append([x0, x1])
    return [(b[0], b[1]) for b in bands]


# ---------------------------------------------------------------------- metadata
def _decode(value: Any) -> str | None:
    if isinstance(value, bytes):
        text = decode_text(value)
    elif isinstance(value, str):
        text = value
    else:
        return None
    text = " ".join(visible_text(text).split())
    return text or None


def _metadata(document: PDFDocument, pages: list[_Page], body_size: float) -> DocumentMetadata:
    info: dict[str, Any] = {}
    for entry in document.info or []:
        if isinstance(entry, dict):
            info.update({str(k): v for k, v in entry.items()})
    title = _decode(info.get("Title"))
    first = pages[0]
    candidates = [b for b in first.blocks if b.box[1] < first.height * 0.4 and b.size > 0]
    if candidates:
        largest = max(candidates, key=lambda b: max(b.line_sizes, default=b.size))
        top_size = max(largest.line_sizes, default=largest.size)
        # The title is the run of lines set in the largest size; authors follow in smaller type.
        title_lines = [
            line
            for line, size in zip(largest.text.split(chr(10)), largest.line_sizes, strict=False)
            if size >= top_size - 0.5
        ]
        layout_title = " ".join(" ".join(title_lines).split())
        if top_size >= body_size + 2 and 8 <= len(layout_title) <= 300:
            title = layout_title
    if title and (not 8 <= len(title) <= 500 or title.lower().endswith((".pdf", ".dvi", ".tex"))):
        title = None
    authors_raw = _decode(info.get("Author"))
    authors = tuple(
        a.strip()
        for a in re.split(r";|,| and ", authors_raw or "")
        if 1 < len(a.strip()) <= _MAX_NAME_LENGTH
    )[:_MAX_AUTHORS]
    first_text = " ".join(b.text for page in pages[:2] for b in page.blocks)
    doi = _DOI.search(first_text)
    arxiv = _ARXIV.search(first_text)
    return DocumentMetadata(
        title=title,
        authors=authors,
        doi=doi.group(1) if doi and len(doi.group(1)) <= _MAX_NAME_LENGTH else None,
        arxiv_id=arxiv.group(1) if arxiv else None,
    )


def is_numeric(text: str) -> bool:
    return bool(_NUMERIC.match(text))
