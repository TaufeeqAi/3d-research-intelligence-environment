"""Finding a quotation in the passage it names and building the span it cites.

Answers and counter-evidence searches show a quotation only after code has found it in the
parsed paper and its locator resolves under rules R1 to R4 (rule C3). Both use the functions
here, so a quotation is checked the same way wherever it is shown.
"""

from collections.abc import Callable, Collection, Iterable
from dataclasses import dataclass
from datetime import datetime
from uuid import UUID

from app.application.library.documents import load_parse_output, locator_rules
from app.application.ports import BlobStore, UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import InvalidInputError
from app.domain.documents.locate import RuleOutcome, locate_within, with_page_notes
from app.domain.documents.models import DocumentTable
from app.domain.documents.parsed import ParsedDocument, sha256_hex
from app.domain.identity.models import Principal
from app.domain.library.models import DocumentAsset, EvidenceSpan, ParseRun
from app.domain.research.models import Passage
from app.domain.research.validation import match_rows, region_boxes, region_cells, region_text
from app.domain.retrieval.chunking import TableLine
from app.domain.vocabulary import ChunkType, SpanKind

type StoreFactory = Callable[[UUID], BlobStore]


@dataclass(slots=True)
class Source:
    """What is needed to check quotations against one parse run, loaded once per answer."""

    parse_run: ParseRun
    asset: DocumentAsset
    document: ParsedDocument | None
    problem: str | None
    file_intact: bool
    tables: list[DocumentTable]


@dataclass(slots=True)
class Located:
    passage: Passage
    span: EvidenceSpan
    rules: list[RuleOutcome]
    match_rules: tuple[str, ...]
    lines: tuple[TableLine, ...] = ()
    context: str = ""

    @property
    def evidence_text(self) -> str:
        """The cited text as a reader sees it: table rows keep their headers."""
        return "\n".join(line.text for line in self.lines) if self.lines else self.span.exact_text


def load_sources(
    uow_factory: UnitOfWorkFactory,
    stores: StoreFactory,
    tenant_id: UUID,
    workspace_id: UUID,
    parse_run_ids: Collection[UUID],
) -> dict[UUID, Source]:
    """What checking quotations needs for each parse run, loaded once; the stored file is
    read here, outside any transaction."""
    store = stores(tenant_id)
    sources: dict[UUID, Source] = {}
    with uow_factory.begin(tenant_id) as uow:
        for parse_run_id in parse_run_ids:
            parse_run = uow.library.get_parse_run(workspace_id, parse_run_id)
            asset = uow.library.get_asset(workspace_id, parse_run.asset_id) if parse_run else None
            if parse_run is None or asset is None:
                continue
            sources[parse_run_id] = Source(
                parse_run=parse_run,
                asset=asset,
                document=None,
                problem=None,
                file_intact=False,
                tables=uow.library.list_tables(parse_run_id),
            )
    for source in sources.values():
        source.document, source.problem = load_parse_output(store, source.parse_run)
        # Rule R1, once per file: the stored file is still the registered one.
        source.file_intact = sha256_hex(store.get(source.asset.storage_key)) == source.asset.sha256
    return sources


def store_spans(uow: UnitOfWork, spans: Iterable[EvidenceSpan]) -> dict[UUID, UUID]:
    """Store the spans that are new. A place that was cited before keeps its span, so citing
    it again adds no row. Returns, for each span given, the id of the stored span."""
    span_ids: dict[UUID, UUID] = {}
    fresh: list[EvidenceSpan] = []
    for span in spans:
        if span.id in span_ids:
            continue
        existing = uow.retrieval.find_span(
            span.parse_run_id,
            span.span_kind,
            span.char_start,
            span.char_end,
            span.table_id,
            span.content_hash,
        )
        if existing is not None and existing.cell_refs == span.cell_refs:
            span_ids[span.id] = existing.id
            continue
        twin = next((f for f in fresh if _same_place(f, span)), None)
        span_ids[span.id] = twin.id if twin else span.id
        if twin is None:
            fresh.append(span)
    uow.library.add_spans(fresh)
    return span_ids


def _same_place(first: EvidenceSpan, second: EvidenceSpan) -> bool:
    return (
        first.parse_run_id == second.parse_run_id
        and first.span_kind is second.span_kind
        and first.char_start == second.char_start
        and first.char_end == second.char_end
        and first.table_id == second.table_id
        and first.content_hash == second.content_hash
        and first.cell_refs == second.cell_refs
    )


def locate(
    source: Source | None, passage: Passage, quote: str, now: datetime, principal: Principal
) -> Located | str:
    """Find a quotation in the passage it names and build the span it cites."""
    if source is None:
        return "source_missing"
    if source.document is None:
        return source.problem or "parse_output_not_stored"
    chunk = passage.chunk
    document = source.document
    try:
        if chunk.chunk_type is ChunkType.TABLE:
            position = next(
                (i for i, table in enumerate(source.tables) if table.id == chunk.table_id), None
            )
            if position is None or position >= len(document.tables):
                return "table_missing"
            parsed = document.tables[position]
            lines = tuple(match_rows(parsed, quote))
            if not lines:
                return "quote_not_in_table"
            cells = region_cells(parsed, lines)
            span = EvidenceSpan.create(
                parse_run=source.parse_run,
                span_kind=SpanKind.TABLE_REGION,
                page_start=parsed.page,
                page_end=parsed.page,
                exact_text=region_text(parsed, cells),
                table_id=chunk.table_id,
                cell_refs=cells,
                bounding_boxes=region_boxes(parsed, cells),
                section_id=chunk.section_id,
                page_count=source.parse_run.page_count,
                created_at=now,
                created_by=principal.user_id,
            )
            rules = with_page_notes(document, parsed.page, ("table_rows",))
            located = Located(passage, span, [], rules, lines, chunk.text)
            table: DocumentTable | None = source.tables[position]
        else:
            if chunk.char_start is None or chunk.char_end is None:
                return "passage_without_offsets"
            match = locate_within(document, quote, chunk.char_start, chunk.char_end)
            if match is None:
                return "quote_not_in_passage"
            span = EvidenceSpan.create(
                parse_run=source.parse_run,
                span_kind=SpanKind.TEXT,
                page_start=match.page_start,
                page_end=match.page_end,
                exact_text=match.exact_text,
                char_start=match.char_start,
                char_end=match.char_end,
                bounding_boxes=match.bounding_boxes,
                section_id=chunk.section_id,
                page_count=source.parse_run.page_count,
                created_at=now,
                created_by=principal.user_id,
            )
            located = Located(
                passage,
                span,
                [],
                match.rules,
                context=document.context(match.char_start, match.char_end),
            )
            table = None
    except InvalidInputError:
        return "span_invalid"
    located.rules = locator_rules(
        span, source.parse_run, source.asset, document, table, file_intact=source.file_intact
    )
    failed = next((rule for rule in located.rules if not rule.passed), None)
    if failed is not None:
        # Rule C3: a citation whose locator does not resolve is not a citation.
        return f"locator_{failed.rule}_{failed.reason}"
    return located
