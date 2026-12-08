"""Publications, their versions and stored files, and evidence spans (ontology §3.2, §3.3)."""

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any
from uuid import UUID

from app.domain.common.errors import InvalidInputError
from app.domain.common.ids import new_id
from app.domain.common.text import content_hash, normalize_text
from app.domain.vocabulary import (
    AccessBasis,
    AssetKind,
    ParseStatus,
    PublicationType,
    RetractionStatus,
    SpanKind,
    VersionKind,
    VersionSource,
)


@dataclass(frozen=True, slots=True)
class Paper:
    """The identity of a publication, independent of any revision."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    title: str
    publication_type: PublicationType
    venue: str | None
    year: int | None
    retraction_status: RetractionStatus
    license: str | None
    access_basis: AccessBasis
    redistribution_allowed: bool
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class PaperVersion:
    """One specific revision whose content was actually processed."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_id: UUID
    version_label: str
    version_kind: VersionKind
    source: VersionSource
    released_at: date | None
    supersedes_version_id: UUID | None
    primary_asset_id: UUID | None
    content_hash: str
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class DocumentAsset:
    """A stored file. Immutable."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_kind: AssetKind
    storage_key: str
    sha256: str
    byte_size: int
    media_type: str
    page_count: int | None
    origin_url: str | None
    created_at: datetime
    created_by: UUID | None


def storage_key_for(tenant_id: UUID, workspace_id: UUID, asset_id: UUID, sha256: str) -> str:
    """Object-storage key for an asset. Derived by the backend; never a public URL."""
    return f"tenants/{tenant_id}/workspaces/{workspace_id}/assets/{asset_id}/{sha256}"


@dataclass(frozen=True, slots=True)
class ParseRun:
    """One execution of a parser over one asset. Immutable."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    parser_name: str
    parser_version: str
    parser_config_hash: str | None
    output_storage_key: str | None
    output_hash: str | None
    status: ParseStatus
    page_coordinate_system: str
    created_at: datetime
    created_by: UUID | None
    page_count: int | None = None


_TEXT_KINDS = frozenset({SpanKind.TEXT, SpanKind.FIGURE_CAPTION})
_TABLE_KINDS = frozenset({SpanKind.TABLE_CELL, SpanKind.TABLE_REGION})


@dataclass(frozen=True, slots=True)
class BoundingBox:
    """A highlight rectangle in PDF points, origin at the top-left of the page."""

    page: int
    x0: float
    y0: float
    x1: float
    y1: float

    def as_json(self) -> dict[str, float | int]:
        return {"page": self.page, "x0": self.x0, "y0": self.y0, "x1": self.x1, "y1": self.y1}

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> BoundingBox:
        return cls(int(value["page"]), value["x0"], value["y0"], value["x1"], value["y1"])


@dataclass(frozen=True, slots=True)
class CellRef:
    row: int
    column: int

    def as_json(self) -> dict[str, int]:
        return {"row": self.row, "column": self.column}

    @classmethod
    def from_json(cls, value: Mapping[str, Any]) -> CellRef:
        return cls(int(value["row"]), int(value["column"]))


@dataclass(frozen=True, slots=True)
class EvidenceSpan:
    """An exact, resolvable location in one paper version. Immutable."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    parse_run_id: UUID
    span_kind: SpanKind
    section_id: UUID | None
    page_start: int
    page_end: int
    char_start: int | None
    char_end: int | None
    table_id: UUID | None
    cell_refs: tuple[CellRef, ...] | None
    bounding_boxes: tuple[BoundingBox, ...]
    exact_text: str
    normalized_text: str
    content_hash: str
    created_at: datetime
    created_by: UUID | None

    @classmethod
    def create(
        cls,
        *,
        parse_run: ParseRun,
        span_kind: SpanKind,
        page_start: int,
        page_end: int,
        exact_text: str,
        char_start: int | None = None,
        char_end: int | None = None,
        table_id: UUID | None = None,
        cell_refs: Sequence[CellRef] | None = None,
        bounding_boxes: Sequence[BoundingBox] = (),
        section_id: UUID | None = None,
        page_count: int | None = None,
        created_at: datetime,
        created_by: UUID | None,
    ) -> EvidenceSpan:
        """Build a span anchored to a parse run, with the comparison text computed here.

        The caller never supplies ``normalized_text`` or ``content_hash``.
        """
        if parse_run.status is ParseStatus.FAILED:
            raise InvalidInputError("evidence cannot be anchored to a failed parse run")
        if page_start < 1 or page_end < page_start:
            raise InvalidInputError("pages are 1-based and page_end must not precede page_start")
        if page_count is not None and page_end > page_count:
            raise InvalidInputError(f"page {page_end} is beyond the document's {page_count} pages")
        if (char_start is None) != (char_end is None):
            raise InvalidInputError("char_start and char_end must be given together")
        if char_start is not None and char_end is not None and not 0 <= char_start < char_end:
            raise InvalidInputError("character offsets must satisfy 0 <= char_start < char_end")
        if span_kind in _TEXT_KINDS and char_start is None:
            raise InvalidInputError(f"a {span_kind.value} span needs character offsets")
        if span_kind in _TABLE_KINDS and (table_id is None or not cell_refs):
            raise InvalidInputError(f"a {span_kind.value} span needs a table and cell references")
        if span_kind is SpanKind.TABLE_CELL and cell_refs is not None and len(cell_refs) != 1:
            raise InvalidInputError("a table_cell span references exactly one cell")
        for cell in cell_refs or ():
            if cell.row < 0 or cell.column < 0:
                raise InvalidInputError("cell references use zero-based, non-negative indexes")
        for box in bounding_boxes:
            if not page_start <= box.page <= page_end:
                raise InvalidInputError("every bounding box must lie on a page of the span")
            if box.x0 < 0 or box.y0 < 0 or box.x1 <= box.x0 or box.y1 <= box.y0:
                raise InvalidInputError("bounding boxes need x0 < x1 and y0 < y1, all non-negative")

        normalized = normalize_text(exact_text)
        if not normalized:
            raise InvalidInputError("exact_text must contain visible characters")
        return cls(
            id=new_id(),
            tenant_id=parse_run.tenant_id,
            workspace_id=parse_run.workspace_id,
            paper_version_id=parse_run.paper_version_id,
            asset_id=parse_run.asset_id,
            parse_run_id=parse_run.id,
            span_kind=span_kind,
            section_id=section_id,
            page_start=page_start,
            page_end=page_end,
            char_start=char_start,
            char_end=char_end,
            table_id=table_id,
            cell_refs=tuple(cell_refs) if cell_refs else None,
            bounding_boxes=tuple(bounding_boxes),
            exact_text=exact_text,
            normalized_text=normalized,
            content_hash=content_hash(normalized),
            created_at=created_at,
            created_by=created_by,
        )
