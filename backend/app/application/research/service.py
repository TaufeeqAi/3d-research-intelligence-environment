"""Answering a question over a project's papers (workflow B, the baseline pipeline of ADR-022).

    question -> plan -> retrieve -> draft -> check quotations and numbers -> check support
             -> answer with its evidence bundle

The steps run in order inside one request. Each one is bounded: a fixed number of passages, a
fixed number of statements, a token budget, no tools and no loops. The run is recorded before
the work starts and finished with either the answer or the failure, so nothing is lost when a
provider fails half way.

What reaches the user as a supported statement has passed, in code: every quotation found in
the passage it names (V1), the resulting span resolving under locator rules R1 to R4 (C3), and
every number of the statement printed in its quotations (V2, C5). A statement that is not itself
a quotation also needs the independent support check (V3, C4). Everything else is returned in a
separate list with the reason, never mixed into the answer.

When the question is about reported results, the answer also carries them as a table computed
by code: each result with its conditions and its comparability with the best one. A statement
that states a result's value and cites its evidence is linked to that result, so its number is
read with the conditions it was measured under (requirement C3).
"""

from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.library.documents import load_parse_output, locator_rules
from app.application.ports import (
    BlobStore,
    SupportVerifier,
    Synthesizer,
    UnitOfWorkFactory,
)
from app.application.retrieval.service import (
    Corpus,
    RetrievalService,
    Retrieved,
    check_question,
)
from app.domain.common.errors import DomainError, InvalidInputError, NotFoundError
from app.domain.common.numbers import check_numbers
from app.domain.documents.locate import RuleOutcome, locate_within
from app.domain.documents.models import DocumentTable
from app.domain.documents.parsed import ParsedDocument, sha256_hex
from app.domain.extraction.contracts import SupportQuestion
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.ingestion.models import IngestionFailure
from app.domain.library.models import DocumentAsset, EvidenceSpan, ParseRun
from app.domain.research.models import (
    AnswerStatus,
    CitationRecord,
    Draft,
    DraftStatement,
    Passage,
    SupportBasis,
)
from app.domain.research.routing import GRAPHRAG_PATHS, RetrievalPath
from app.domain.research.structured import results_stated
from app.domain.research.validation import (
    is_table_row,
    is_verbatim,
    match_rows,
    region_boxes,
    region_cells,
    region_text,
)
from app.domain.retrieval.chunking import TableLine
from app.domain.retrieval.models import IndexScope, RetrievalMode
from app.domain.retrieval.records import RunRecord
from app.domain.vocabulary import ChunkType, FailureClass, SpanKind, VerificationStatus

type StoreFactory = Callable[[UUID], BlobStore]

RESEARCH = "research"
# Rough characters per token, to refuse oversized work before calling a model.
_CHARS_PER_TOKEN = 3.5
_LIMITATIONS = (
    "Only the papers selected into this project and already indexed were searched.",
    "Reference lists and acknowledgements are not searched.",
    "No search for counter-evidence was run for this answer.",
)
_STALE_INDEX = (
    "The community index was built before the latest changes to the knowledge graph; "
    "themes may be missing recent papers."
)


@dataclass(frozen=True, slots=True)
class ResearchSettings:
    top_k: int = 8
    max_statements: int = 6
    token_budget: int = 60_000
    max_output_tokens: int = 8_000


@dataclass(slots=True)
class _Source:
    """What is needed to check quotations against one parse run, loaded once per answer."""

    parse_run: ParseRun
    asset: DocumentAsset
    document: ParsedDocument | None
    problem: str | None
    file_intact: bool
    tables: list[DocumentTable]


@dataclass(slots=True)
class _Located:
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


@dataclass(slots=True)
class _Checked:
    statement: DraftStatement
    located: list[_Located] = field(default_factory=list)
    problems: list[dict[str, Any]] = field(default_factory=list)
    reasons: list[str] = field(default_factory=list)
    numeric: dict[str, Any] = field(default_factory=dict)
    basis: SupportBasis | None = None
    support: dict[str, Any] | None = None

    @property
    def supported(self) -> bool:
        return self.basis is not None and not self.reasons


# Told what a run has done so far: the stage name and a few counts. Called on the thread
# that runs the question; it must not raise.
ProgressListener = Callable[[str, Mapping[str, Any]], None]


def _ignore(_stage: str, _data: Mapping[str, Any]) -> None:
    return None


class ResearchService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        retrieval: RetrievalService,
        synthesizer: Synthesizer,
        verifier: SupportVerifier | None,
        *,
        settings: ResearchSettings | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._stores = stores
        self._retrieval = retrieval
        self._synthesizer = synthesizer
        self._verifier = verifier
        self._settings = settings or ResearchSettings()
        self._clock = clock

    def versions(self) -> dict[str, Any]:
        verifier = self._verifier.identity if self._verifier else None
        return {
            **self._retrieval.versions(),
            "synthesizer": self._synthesizer.identity.as_json(),
            "support_verifier": {"id": verifier.verifier_id, "version": verifier.version}
            if verifier
            else None,
        }

    # ------------------------------------------------------------------------- reads
    def get(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, run_id: UUID
    ) -> RunRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._retrieval.project(uow, workspace_id, project_id)
            run = uow.retrieval.get_run(RESEARCH, project_id, run_id)
            if run is None:
                raise NotFoundError("research run", run_id)
            return run

    def list_runs(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, limit: int, offset: int
    ) -> list[RunRecord]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._retrieval.project(uow, workspace_id, project_id)
            return uow.retrieval.list_runs(RESEARCH, project_id, limit, offset)

    def check_project(self, principal: Principal, workspace_id: UUID, project_id: UUID) -> None:
        """Raise what ask() would raise for a project the caller cannot ask about."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._retrieval.project(uow, workspace_id, project_id)

    # --------------------------------------------------------------------------- ask
    def ask(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        question: str,
        mode: RetrievalMode | None = None,
        top_k: int | None = None,
        paper_ids: Sequence[UUID] | None = None,
        paths: Collection[RetrievalPath] | None = None,
        progress: ProgressListener = _ignore,
    ) -> RunRecord:
        """Answer a question from the project's papers; ``progress`` hears each stage.

        ``paths`` runs exactly those retrieval paths besides text; without it the router
        chooses among the configured ones.
        """
        text = check_question(question)
        limit = top_k or self._settings.top_k
        request = self._retrieval.routed(paths)
        scope = IndexScope(principal.tenant_id, workspace_id)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._retrieval.project(uow, workspace_id, project_id)
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            run = RunRecord.start(
                tenant_id=principal.tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                configuration={
                    "requested_mode": mode.value if mode else None,
                    "top_k": limit,
                    "max_statements": self._settings.max_statements,
                    "token_budget": self._settings.token_budget,
                    "paths": request.as_json(),
                },
                inputs={
                    "question": text,
                    "paper_ids": [str(p) for p in paper_ids] if paper_ids is not None else None,
                },
                versions=self.versions(),
                now=self._clock(),
                created_by=principal.user_id,
            )
            uow.retrieval.add_run(RESEARCH, run)
        progress("started", {"run_id": str(run.id), "papers_in_scope": len(corpus.papers)})

        try:
            with self._uow.begin(principal.tenant_id) as uow:
                retrieved = self._retrieval.retrieve(
                    uow,
                    scope,
                    corpus,
                    text,
                    mode=mode,
                    top_k=limit,
                    paper_ids=paper_ids,
                    paths=request,
                )
            progress(
                "retrieved",
                {
                    "passages": len(retrieved.hits),
                    "mode": retrieved.mode.value,
                    "queries": [query.text for query in retrieved.plan.queries],
                    "paths": [path.value for path in retrieved.routing.paths]
                    if retrieved.routing
                    else ["text"],
                },
            )
            passages = [
                Passage(
                    key=f"E{hit.rank}",
                    chunk=hit.chunk,
                    paper_id=hit.paper_id,
                    paper_title=hit.paper_title,
                    version_label=hit.version_label,
                    rank=hit.rank,
                    score=hit.retrieval_score,
                )
                for hit in retrieved.hits
            ]
            draft = self._draft(text, passages)
            progress("drafted", {"statements": len(draft.statements)})
            checked = self._check(principal, workspace_id, passages, draft)
            supported = sum(1 for item in checked if item.supported)
            progress("checked", {"supported": supported, "unsupported": len(checked) - supported})
        except IngestionFailure as failure:
            return self._fail(run, failure.failure_class, failure.detail)
        except InvalidInputError:
            self._fail(run, FailureClass.INVALID_INPUT, "the request was not valid")
            raise
        except DomainError as error:
            self._fail(run, FailureClass.PROVIDER_ERROR, error.detail)
            raise
        except Exception:
            self._fail(run, FailureClass.INTERNAL_ERROR, "the run stopped unexpectedly")
            raise
        return self._finish(principal, run, corpus, retrieved, passages, draft, checked)

    def _fail(self, run: RunRecord, failure_class: FailureClass, message: str) -> RunRecord:
        failed = run.failed(
            {"failure_class": failure_class.value, "message": message}, self._clock()
        )
        with self._uow.begin(run.tenant_id) as uow:
            uow.retrieval.finish_run(RESEARCH, failed)
        return failed

    def _draft(self, question: str, passages: Sequence[Passage]) -> Draft:
        if not passages:
            return Draft(
                (), insufficient=True, note="nothing was retrieved from the papers in scope"
            )
        characters = len(question) + sum(len(passage.chunk.text) for passage in passages)
        estimated = int(characters / _CHARS_PER_TOKEN) + self._settings.max_output_tokens
        if estimated > self._settings.token_budget:
            raise IngestionFailure(
                FailureClass.BUDGET_EXCEEDED,
                f"the answer would need about {estimated} tokens; the budget is "
                f"{self._settings.token_budget}",
            )
        draft = self._synthesizer.synthesize(
            question, passages, max_statements=self._settings.max_statements
        )
        if draft.input_tokens + draft.output_tokens > self._settings.token_budget:
            raise IngestionFailure(
                FailureClass.BUDGET_EXCEEDED,
                f"the answer used {draft.input_tokens + draft.output_tokens} tokens; the budget "
                f"is {self._settings.token_budget}",
            )
        return draft

    # ------------------------------------------------------------------------ checks
    def _check(
        self, principal: Principal, workspace_id: UUID, passages: Sequence[Passage], draft: Draft
    ) -> list[_Checked]:
        sources = self._sources(principal.tenant_id, workspace_id, passages, draft)
        by_key = {passage.key: passage for passage in passages}
        now = self._clock()
        checked: list[_Checked] = []
        for statement in draft.statements[: self._settings.max_statements]:
            item = _Checked(statement)
            for citation in statement.citations:
                passage = by_key.get(citation.passage_key)
                if passage is None:
                    item.problems.append(
                        {"passage": citation.passage_key, "reason": "unknown_passage"}
                    )
                    continue
                found = _locate(
                    sources[passage.chunk.parse_run_id], passage, citation.quote, now, principal
                )
                if isinstance(found, str):
                    item.problems.append({"passage": passage.key, "reason": found})
                else:
                    item.located.append(found)
            if not item.located:
                # Rule C1: a statement without a citation that holds is not part of the answer.
                item.reasons.append("no_valid_citation")
                checked.append(item)
                continue
            numeric = check_numbers(
                statement.text, " ".join(located.evidence_text for located in item.located)
            )
            item.numeric = numeric.as_json()
            if numeric.applicable and not numeric.passed:
                item.reasons.append("number_not_in_evidence")
            if is_verbatim(statement.text, [located.span.exact_text for located in item.located]):
                item.basis = SupportBasis.VERBATIM
            elif any(is_table_row(statement.text, located.lines) for located in item.located):
                item.basis = SupportBasis.TABLE_ROW
            checked.append(item)
        self._check_support(checked)
        return checked

    def _check_support(self, checked: list[_Checked]) -> None:
        """Layer V3 for statements that say more than their quotations do."""
        pending = [
            (index, item)
            for index, item in enumerate(checked)
            if item.located and item.basis is None and not item.reasons
        ]
        if not pending:
            return
        if self._verifier is None:
            for _, item in pending:
                item.reasons.append("support_not_checked")
            return
        questions = [
            SupportQuestion(
                key=f"s{index}",
                proposition=item.statement.text,
                evidence="\n".join(located.evidence_text for located in item.located),
                context="\n\n".join(located.context for located in item.located),
                section=item.located[0].passage.chunk.heading_text,
            )
            for index, item in pending
        ]
        verdicts = {verdict.key: verdict for verdict in self._verifier.check(questions)}
        identity = self._verifier.identity
        for index, item in pending:
            verdict = verdicts.get(f"s{index}")
            item.support = {
                "outcome": "passed" if verdict and verdict.supported else "failed",
                "verdict": verdict.verdict if verdict else "no_verdict",
                "reason": verdict.reason if verdict else "the checker gave no verdict",
                "verifier": identity.verifier_id,
                "verifier_version": identity.version,
            }
            if verdict is not None and verdict.supported:
                item.basis = SupportBasis.SUPPORT_CHECK
            else:
                item.reasons.append("not_supported")

    def _sources(
        self, tenant_id: UUID, workspace_id: UUID, passages: Sequence[Passage], draft: Draft
    ) -> dict[UUID, _Source]:
        cited = {citation.passage_key for s in draft.statements for citation in s.citations}
        parse_runs = {p.chunk.parse_run_id for p in passages if p.key in cited}
        store = self._stores(tenant_id)
        sources: dict[UUID, _Source] = {}
        with self._uow.begin(tenant_id) as uow:
            for parse_run_id in parse_runs:
                parse_run = uow.library.get_parse_run(workspace_id, parse_run_id)
                asset = (
                    uow.library.get_asset(workspace_id, parse_run.asset_id) if parse_run else None
                )
                if parse_run is None or asset is None:
                    continue
                sources[parse_run_id] = _Source(
                    parse_run=parse_run,
                    asset=asset,
                    document=None,
                    problem=None,
                    file_intact=False,
                    tables=uow.library.list_tables(parse_run_id),
                )
        for source in sources.values():
            source.document, source.problem = load_parse_output(store, source.parse_run)
            # Rule R1, once per file and answer: the stored file is still the registered one.
            source.file_intact = (
                sha256_hex(store.get(source.asset.storage_key)) == source.asset.sha256
            )
        return sources

    # ------------------------------------------------------------------------ finish
    def _finish(
        self,
        principal: Principal,
        run: RunRecord,
        corpus: Corpus,
        retrieved: Retrieved,
        passages: Sequence[Passage],
        draft: Draft,
        checked: Sequence[_Checked],
    ) -> RunRecord:
        supported = [item for item in checked if item.supported]
        with self._uow.begin(run.tenant_id) as uow:
            # A place that was cited before keeps its span; citing it again adds no row.
            span_ids: dict[UUID, UUID] = {}
            fresh: list[EvidenceSpan] = []
            for item in supported:
                for located in item.located:
                    span = located.span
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
                    elif span.id not in span_ids:
                        span_ids[span.id] = span.id
                        fresh.append(span)
            uow.library.add_spans(fresh)

            outputs, records = _answer(
                run.inputs["question"], corpus, retrieved, passages, draft, checked, span_ids
            )
            finished = run.succeeded(outputs, self._clock())
            uow.retrieval.finish_run(RESEARCH, finished)
            uow.retrieval.add_citations(finished, records)
            uow.activity.record(
                actor=principal,
                action="research_run.completed",
                object_type="research_run",
                object_id=run.id,
                workspace_id=run.workspace_id,
                project_id=run.project_id,
                after={
                    "status": outputs["status"],
                    "statements": len(outputs["statements"]),
                    "citations": len(records),
                    "unsupported": len(outputs["unsupported"]),
                },
            )
        return finished


def _locate(
    source: _Source | None, passage: Passage, quote: str, now: datetime, principal: Principal
) -> _Located | str:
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
            located = _Located(passage, span, [], ("table_rows",), lines, chunk.text)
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
            located = _Located(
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


def _answer(
    question: str,
    corpus: Corpus,
    retrieved: Retrieved,
    passages: Sequence[Passage],
    draft: Draft,
    checked: Sequence[_Checked],
    span_ids: Mapping[UUID, UUID],
) -> tuple[dict[str, Any], list[CitationRecord]]:
    """The stored answer with its evidence bundle, and the citation rows that mirror it."""
    statements: list[dict[str, Any]] = []
    citations: list[dict[str, Any]] = []
    unsupported: list[dict[str, Any]] = []
    records: list[CitationRecord] = []
    numbers: dict[UUID, int] = {}
    result_rows = retrieved.structured.rows if retrieved.structured else ()

    for item in checked:
        if not item.supported:
            unsupported.append(
                {
                    "text": item.statement.text,
                    "reasons": item.reasons,
                    "problems": item.problems,
                    "numeric": item.numeric or None,
                    "support": item.support,
                    "quotes": [located.evidence_text for located in item.located],
                }
            )
            continue
        status = (
            VerificationStatus.SUPPORT_VERIFIED
            if item.basis is SupportBasis.SUPPORT_CHECK
            else VerificationStatus.LOCATOR_VERIFIED
        )
        markers: list[int] = []
        for ordinal, located in enumerate(item.located):
            span_id = span_ids[located.span.id]
            layers = {
                "V1": {"outcome": "passed", "rules": list(located.match_rules)},
                "V2": item.numeric,
                "V3": item.support,
                "locator": [rule.as_json() for rule in located.rules],
                "basis": item.basis.value if item.basis else None,
            }
            if span_id not in numbers:
                numbers[span_id] = len(numbers) + 1
                span, chunk = located.span, located.passage.chunk
                citations.append(
                    {
                        "number": numbers[span_id],
                        "span_id": str(span_id),
                        "passage": located.passage.key,
                        "paper_id": str(located.passage.paper_id),
                        "paper_title": located.passage.paper_title,
                        "paper_version_id": str(span.paper_version_id),
                        "version_label": located.passage.version_label,
                        "retraction_status": corpus.retraction_status(located.passage.paper_id),
                        "asset_id": str(span.asset_id),
                        "parse_run_id": str(span.parse_run_id),
                        "span_kind": span.span_kind.value,
                        "section": chunk.heading_text,
                        "page_start": span.page_start,
                        "page_end": span.page_end,
                        "exact_text": span.exact_text,
                        "display_text": located.evidence_text,
                        "verification_status": status.value,
                        "layers": layers,
                    }
                )
            markers.append(numbers[span_id])
            records.append(CitationRecord(span_id, len(statements), ordinal, status, layers))
        cited_chunks = {located.passage.chunk.id for located in item.located}
        statements.append(
            {
                "ordinal": len(statements),
                "text": item.statement.text,
                "basis": item.basis.value if item.basis else None,
                "citations": markers,
                "results": [str(result) for result in results_stated(
                    item.statement.text, cited_chunks, result_rows)],
            }
        )  # fmt: skip

    if not statements:
        status_value = AnswerStatus.INSUFFICIENT_EVIDENCE
    elif draft.insufficient:
        status_value = AnswerStatus.PARTIALLY_ANSWERED
    else:
        status_value = AnswerStatus.ANSWERED
    text = " ".join(
        f"{statement['text']} {''.join(f'[{n}]' for n in statement['citations'])}"
        for statement in statements
    )
    outputs = {
        "question": question,
        "status": status_value.value,
        "text": text,
        "statements": statements,
        "citations": citations,
        "unsupported": unsupported,
        "note": draft.note,
        "comparisons": [c.as_json() for c in retrieved.structured.comparisons]
        if retrieved.structured
        else [],
        "coverage": _coverage(corpus, retrieved, passages),
        "retrieval": retrieved.as_json(),
        "usage": {
            "input_tokens": draft.input_tokens,
            "output_tokens": draft.output_tokens,
            "cost_estimate_usd": str(draft.cost_estimate_usd)
            if draft.cost_estimate_usd is not None
            else None,
        },
    }
    return outputs, records


def _coverage(corpus: Corpus, retrieved: Retrieved, passages: Sequence[Passage]) -> dict[str, Any]:
    """What was searched, by which paths, and what that leaves out."""
    limitations = list(_LIMITATIONS)
    communities: list[dict[str, Any]] = []
    for path in sorted(GRAPHRAG_PATHS):
        found = retrieved.notes.get(path.value)
        if not found:
            continue
        if found.get("stale") and _STALE_INDEX not in limitations:
            limitations.append(_STALE_INDEX)
        communities.extend(
            {**community, "path": path.value, "index_version": found.get("index_version")}
            for community in found.get("communities", [])
        )
    routing = retrieved.routing
    return {
        **corpus.as_json(),
        "retrieval_mode": retrieved.mode.value,
        "queries": [query.text for query in retrieved.plan.queries],
        "passages_considered": len(passages),
        "paths": [path.value for path in routing.paths] if routing else ["text"],
        "path_reasons": {path.value: reason for path, reason in routing.reasons.items()
                         if path in routing.paths} if routing else {},
        # Communities whose evidence was searched; their reports are a guide, never cited.
        "communities": communities,
        "limitations": limitations,
    }  # fmt: skip
