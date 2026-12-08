"""Deterministic checks on a drafted statement and its quotations (rules C1 to C5).

These are the checks that need no model. A quotation attributed to a text passage must be found
inside that passage; one attributed to a table must match whole rows of it. Every number in the
statement must be printed in the cited text (layer V2). A statement that is nothing but its
quotation needs no further support check; anything else does (layer V3), and without one it is
not shown as supported.
"""

from collections.abc import Sequence

from app.domain.common.text import normalize_text
from app.domain.documents.locate import MIN_QUOTE_LENGTH
from app.domain.documents.parsed import ParsedTable
from app.domain.library.models import BoundingBox, CellRef
from app.domain.retrieval.chunking import TableLine, table_lines


def match_rows(table: ParsedTable, quote: str) -> list[TableLine]:
    """Rows of ``table`` that the quotation reproduces, as the table chunk writes them."""
    needle = normalize_text(quote)
    matched: list[TableLine] = []
    for line in table_lines(table):
        if line.row is None:
            continue
        text = normalize_text(line.text)
        if text and (text in needle or (len(needle) >= MIN_QUOTE_LENGTH and needle in text)):
            matched.append(line)
    return matched


def region_cells(table: ParsedTable, lines: Sequence[TableLine]) -> tuple[CellRef, ...]:
    """The cells of the matched rows, preceded by the header cells above their columns."""
    columns = sorted({ref.column for line in lines for ref in line.cells})
    headers: list[CellRef] = []
    for row in range(table.header_rows):
        for column in columns:
            cell = table.cell(row, column)
            if cell is not None and cell.text.strip():
                headers.append(CellRef(cell.row, cell.column))
    body = [ref for line in lines for ref in line.cells]
    return tuple(dict.fromkeys([*headers, *body]))


def region_text(table: ParsedTable, cells: Sequence[CellRef]) -> str:
    """The text of a table span: its cells in order, as locator rule R3 compares them."""
    texts: list[str] = []
    for ref in cells:
        cell = table.cell(ref.row, ref.column)
        if cell is not None:
            texts.append(cell.text)
    return " ".join(texts)


def region_boxes(table: ParsedTable, cells: Sequence[CellRef]) -> tuple[BoundingBox, ...]:
    boxes: list[BoundingBox] = []
    for ref in cells:
        cell = table.cell(ref.row, ref.column)
        if cell is None or cell.box is None:
            continue
        x0, y0, x1, y1 = cell.box
        if x0 >= 0 and y0 >= 0 and x1 > x0 and y1 > y0:
            boxes.append(BoundingBox(table.page, x0, y0, x1, y1))
    return tuple(boxes)


def is_verbatim(statement: str, quotations: Sequence[str]) -> bool:
    """Whether the statement says nothing beyond one of its quotations."""
    text = normalize_text(statement)
    return bool(text) and any(text in normalize_text(quotation) for quotation in quotations)


def is_table_row(statement: str, lines: Sequence[TableLine]) -> bool:
    text = normalize_text(statement)
    return bool(text) and any(text == normalize_text(line.text) for line in lines)
