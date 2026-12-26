"""Reading what ingestion stored about a document: the file, its parses and their structure,
and the resolution of an evidence span back to the exact place it came from (locator rules
R1-R4 of the Evidence Policy)."""

from collections.abc import Callable
from dataclasses import dataclass, field
from uuid import UUID

from app.application.access import open_workspace
from app.application.ports import BlobStore, UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import InvariantViolationError, NotFoundError
from app.domain.documents.locate import (
    RuleOutcome,
    SpanNotice,
    check_geometry,
    check_table_locator,
    check_text_locator,
    with_notes,
    with_page_notes,
)
from app.domain.documents.models import DocumentFigure, DocumentSection, DocumentTable
from app.domain.documents.parsed import ParsedDocument, sha256_hex
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.models import DocumentAsset, EvidenceSpan, ParseRun
from app.domain.vocabulary import SpanKind

type StoreFactory = Callable[[UUID], BlobStore]


@dataclass(frozen=True, slots=True)
class DocumentStructure:
    parse_run: ParseRun
    sections: list[DocumentSection]
    tables: list[DocumentTable]
    figures: list[DocumentFigure]


@dataclass(frozen=True, slots=True)
class SpanResolution:
    span: EvidenceSpan
    parse_run: ParseRun
    asset: DocumentAsset
    # One outcome per rule that could be checked. A rule that needs data the deployment does
    # not have (a parse without stored output) is reported as not checked, never as passed.
    rules: list[RuleOutcome]
    # What the reader should know about the page although the span resolves.
    notices: list[SpanNotice] = field(default_factory=list)

    @property
    def resolved(self) -> bool:
        return all(rule.passed for rule in self.rules)


class DocumentService:
    def __init__(self, uow: UnitOfWorkFactory, stores: StoreFactory) -> None:
        self._uow = uow
        self._stores = stores

    def asset_content(
        self, principal: Principal, workspace_id: UUID, asset_id: UUID
    ) -> tuple[DocumentAsset, bytes]:
        """The stored file, after checking it is still the file that was registered (R1)."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            asset = uow.library.get_asset(workspace_id, asset_id)
            if asset is None:
                raise NotFoundError("document asset", asset_id)
        data = self._stores(principal.tenant_id).get(asset.storage_key)
        if sha256_hex(data) != asset.sha256:
            raise InvariantViolationError(
                "the stored file does not match its recorded checksum (locator rule R1)"
            )
        return asset, data

    def list_parse_runs(
        self, principal: Principal, workspace_id: UUID, version_id: UUID
    ) -> list[ParseRun]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if uow.library.get_version(workspace_id, version_id) is None:
                raise NotFoundError("paper version", version_id)
            return uow.library.list_parse_runs(workspace_id, version_id)

    def structure(
        self, principal: Principal, workspace_id: UUID, parse_run_id: UUID
    ) -> DocumentStructure:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            parse_run = self._parse_run(uow, workspace_id, parse_run_id)
            return DocumentStructure(
                parse_run,
                uow.library.list_sections(parse_run.id),
                uow.library.list_tables(parse_run.id),
                uow.library.list_figures(parse_run.id),
            )

    def resolve_span(
        self, principal: Principal, workspace_id: UUID, span_id: UUID, *, verify_file: bool = True
    ) -> SpanResolution:
        """Check that a span still points at what it says, in the version it says.

        R1: the file has its recorded checksum. R2: span, parse run and file belong to the same
        paper version (also enforced by foreign keys). R3: the parse output at the span's
        location holds the span's text. R4: its boxes lie within its pages.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            span = uow.library.get_span(workspace_id, span_id)
            if span is None:
                raise NotFoundError("evidence span", span_id)
            parse_run = self._parse_run(uow, workspace_id, span.parse_run_id)
            asset = uow.library.get_asset(workspace_id, span.asset_id)
            if asset is None:  # pragma: no cover - guaranteed by foreign keys
                raise NotFoundError("document asset", span.asset_id)
            table = uow.library.get_table(workspace_id, span.table_id) if span.table_id else None
        store = self._stores(principal.tenant_id)
        file_intact = (
            sha256_hex(store.get(asset.storage_key)) == asset.sha256 if verify_file else None
        )
        document, problem = load_parse_output(store, parse_run)
        rules = locator_rules(
            span, parse_run, asset, document, table, file_intact=file_intact, problem=problem
        )
        return SpanResolution(span, parse_run, asset, rules, _notices(span, document))

    @staticmethod
    def _parse_run(uow: UnitOfWork, workspace_id: UUID, parse_run_id: UUID) -> ParseRun:
        parse_run = uow.library.get_parse_run(workspace_id, parse_run_id)
        if parse_run is None:
            raise NotFoundError("parse run", parse_run_id)
        return parse_run


def _notices(span: EvidenceSpan, document: ParsedDocument | None) -> list[SpanNotice]:
    if document is None:
        return []
    notices: list[SpanNotice] = []
    if span.char_start is not None and span.char_end is not None:
        rules = with_notes(document, span.char_start, span.char_end, ())
    else:
        rules = with_page_notes(document, span.page_start, ())
    if rules:
        notices.append(SpanNotice.TEXT_OVER_IMAGE)
    if any(span.page_start <= hidden.page <= span.page_end for hidden in document.hidden_text):
        notices.append(SpanNotice.HIDDEN_TEXT_ON_PAGE)
    return notices


def load_parse_output(
    store: BlobStore, parse_run: ParseRun
) -> tuple[ParsedDocument | None, str | None]:
    """The stored output of a parse run, or the reason it cannot be used for rule R3."""
    if parse_run.output_storage_key is None:
        return None, "parse_output_not_stored"
    blob = store.get(parse_run.output_storage_key)
    if parse_run.output_hash and sha256_hex(blob) != parse_run.output_hash:
        return None, "parse_output_changed"
    return ParsedDocument.decode(blob), None


def locator_rules(
    span: EvidenceSpan,
    parse_run: ParseRun,
    asset: DocumentAsset,
    document: ParsedDocument | None,
    table: DocumentTable | None,
    *,
    file_intact: bool | None,
    problem: str | None = None,
) -> list[RuleOutcome]:
    """Rules R1 to R4 for one span. ``file_intact`` is None when R1 was not checked."""
    rules: list[RuleOutcome] = []
    if file_intact is not None:
        rules.append(RuleOutcome("R1", file_intact, None if file_intact else "checksum_mismatch"))
    same_version = (
        span.paper_version_id == parse_run.paper_version_id == asset.paper_version_id
        and parse_run.asset_id == asset.id
        and span.parse_run_id == parse_run.id
    )
    rules.append(RuleOutcome("R2", same_version, None if same_version else "version_mismatch"))
    if document is None:
        rules.append(RuleOutcome("R3", False, problem or "parse_output_not_stored"))
        return rules
    rules.append(_r3(span, document, table))
    rules.append(check_geometry(document, span.bounding_boxes, span.page_start, span.page_end))
    return rules


def _r3(span: EvidenceSpan, document: ParsedDocument, table: DocumentTable | None) -> RuleOutcome:
    if span.span_kind in (SpanKind.TABLE_CELL, SpanKind.TABLE_REGION):
        if table is None or not span.cell_refs:
            return RuleOutcome("R3", False, "table_missing")
        return check_table_locator(table.as_parsed(), span.cell_refs, span.normalized_text)
    if span.char_start is None or span.char_end is None:
        return RuleOutcome("R3", False, "no_offsets")
    return check_text_locator(
        document,
        char_start=span.char_start,
        char_end=span.char_end,
        page_start=span.page_start,
        page_end=span.page_end,
        normalized_text=span.normalized_text,
    )
