"""Document structure stored for a parse run: sections, tables and figures (ontology §3.2)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.documents.parsed import ParsedCell, ParsedTable
from app.domain.vocabulary import SectionKind


@dataclass(frozen=True, slots=True)
class DocumentSection:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    parse_run_id: UUID
    parent_section_id: UUID | None
    ordinal: int
    heading_text: str | None
    level: int
    section_kind: SectionKind
    page_start: int | None
    page_end: int | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class DocumentTable:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    parse_run_id: UUID
    section_id: UUID | None
    label: str | None
    caption_text: str | None
    page: int | None
    bounding_box: Mapping[str, Any] | None
    cells: Sequence[Mapping[str, Any]]
    created_at: datetime
    created_by: UUID | None

    def as_parsed(self, ordinal: int = 0) -> ParsedTable:
        """The stored cells in the parser's form, for locator checks (rule R3)."""
        return ParsedTable(
            ordinal=ordinal,
            label=self.label,
            caption=self.caption_text,
            page=self.page or 1,
            box=None,
            cells=tuple(
                ParsedCell(
                    row=int(c["row"]),
                    column=int(c["column"]),
                    text=str(c["text"]),
                    row_span=int(c.get("row_span", 1)),
                    col_span=int(c.get("col_span", 1)),
                    is_header=bool(c.get("is_header", False)),
                )
                for c in self.cells
            ),
        )


@dataclass(frozen=True, slots=True)
class DocumentFigure:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    parse_run_id: UUID
    section_id: UUID | None
    label: str | None
    caption_text: str | None
    page: int | None
    bounding_box: Mapping[str, Any] | None
    created_at: datetime
    created_by: UUID | None
