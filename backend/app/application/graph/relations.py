"""Deriving canonical relationships and citations from one ingested paper version.

Runs after extraction has persisted its items (the ``paper_version.ingested`` event). It reads
the version's verified records, the stored parse output (for the reference list and the title
page) and the stored extraction output (which entities the paper says it introduces), and
writes, in one transaction:

* relationships with their evidence links (rules ``relations-1``, ``domain/graph/derivation``);
* researcher entities for the paper's authors;
* the reference list as citations, with the reference entry and the sentences that cite it as
  evidence spans, resolved to papers of the workspace where possible;
* resolutions of earlier citations, in other papers, that turn out to cite this paper.

Deriving is idempotent per extraction run: the audit trail records each run derived.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.ingestion import artifacts
from app.application.library.documents import load_parse_output
from app.application.ports import BlobStore, UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import NotFoundError
from app.domain.common.ids import new_id
from app.domain.documents.locate import QuoteLocator, TextMatch
from app.domain.documents.parsed import ParsedDocument
from app.domain.extraction.models import Entity, EvidenceLink, ExtractionRun
from app.domain.extraction.schema import PaperExtraction
from app.domain.extraction.verification import name_key
from app.domain.graph.derivation import (
    RULES_VERSION,
    AuthorFact,
    EntityFact,
    ExperimentFact,
    LinkFact,
    RelationshipDraft,
    ResultFact,
    VersionFacts,
    derive,
)
from app.domain.graph.models import (
    RELATED_ACTION,
    Citation,
    CitationMention,
    Relationship,
    final_entity,
)
from app.domain.graph.references import (
    READER_VERSION,
    CandidatePaper,
    ReferenceEntry,
    candidates_from,
    find_citations_in_text,
    read_references,
    resolve_entry,
)
from app.domain.library.models import EvidenceSpan, PaperVersion, ParseRun
from app.domain.vocabulary import (
    EntityStatus,
    EntityType,
    Origin,
    ReviewStatus,
    RunStatus,
    SpanKind,
    VerificationStatus,
)

type StoreFactory = Callable[[UUID], BlobStore]

MAX_AUTHORS = 50


@dataclass(slots=True)
class DerivationReport:
    paper_version_id: UUID
    extraction_run_id: UUID | None
    relationships: int = 0
    machine_verified: int = 0
    citations: int = 0
    citations_resolved: int = 0
    citation_mentions: int = 0
    resolved_elsewhere: int = 0
    # Papers whose projection must be rebuilt: this one, and those whose citations now resolve.
    papers: set[UUID] = field(default_factory=set)
    skipped: str | None = None

    def as_json(self) -> dict[str, Any]:
        return {
            "paper_version_id": str(self.paper_version_id),
            "extraction_run_id": str(self.extraction_run_id) if self.extraction_run_id else None,
            "relationships": self.relationships,
            "machine_verified": self.machine_verified,
            "citations": self.citations,
            "citations_resolved": self.citations_resolved,
            "citation_mentions": self.citation_mentions,
            "resolved_elsewhere": self.resolved_elsewhere,
            "skipped": self.skipped,
        }


class RelationshipService:
    def __init__(self, uow: UnitOfWorkFactory, stores: StoreFactory, *, clock: Clock = utc_now):
        self._uow = uow
        self._stores = stores
        self._clock = clock

    def derive_version(
        self, tenant_id: UUID, workspace_id: UUID, paper_version_id: UUID
    ) -> DerivationReport:
        report = DerivationReport(paper_version_id, None)
        with self._uow.begin(tenant_id) as uow:
            version = uow.library.get_version(workspace_id, paper_version_id)
            if version is None:
                raise NotFoundError("paper version", paper_version_id)
            report.papers.add(version.paper_id)
            run = _latest_run(uow, workspace_id, paper_version_id)
            if run is None:
                report.skipped = "no_succeeded_extraction"
                return report
            report.extraction_run_id = run.id
            if run.id in uow.graph.derived_runs(paper_version_id):
                report.skipped = "already_derived"
                return report
            parse_run = uow.library.get_parse_run(workspace_id, run.parse_run_id)
        store = self._stores(tenant_id)
        document, problem = (
            (None, "no_parse_run") if parse_run is None else load_parse_output(store, parse_run)
        )
        extraction = _load_extraction(store, run)

        with self._uow.begin(tenant_id) as uow:
            if run.id in uow.graph.derived_runs(paper_version_id):  # another worker was quicker
                report.skipped = "already_derived"
                return report
            writer = _Writer(uow, version, run, parse_run, document, self._clock(), report)
            writer.relationships(extraction)
            if document is not None and parse_run is not None:
                writer.citations()
            writer.resolve_elsewhere()
            uow.activity.record(
                actor=None,
                action=RELATED_ACTION,
                object_type="paper_version",
                object_id=paper_version_id,
                workspace_id=workspace_id,
                after={
                    **report.as_json(),
                    "rules": RULES_VERSION,
                    "reader": READER_VERSION,
                    "parse_output_problem": problem,
                    "papers": sorted(str(p) for p in report.papers),
                },
            )
        return report


def _latest_run(uow: UnitOfWork, workspace_id: UUID, version_id: UUID) -> ExtractionRun | None:
    runs = uow.extraction.list_runs(workspace_id, version_id)  # newest first
    return next((run for run in runs if run.status is RunStatus.SUCCEEDED), None)


def _load_extraction(store: BlobStore, run: ExtractionRun) -> PaperExtraction | None:
    if run.output_storage_key is None:
        return None
    try:
        data = artifacts.load(store.get(run.output_storage_key))
        return PaperExtraction.model_validate(data["extraction"])
    except NotFoundError, KeyError, ValueError:
        return None


@dataclass
class _Writer:
    uow: UnitOfWork
    version: PaperVersion
    run: ExtractionRun
    parse_run: ParseRun | None
    document: ParsedDocument | None
    now: datetime
    report: DerivationReport
    _locator: QuoteLocator | None = None
    _section_ids: dict[int, UUID] | None = None

    @property
    def workspace_id(self) -> UUID:
        return self.version.workspace_id

    @property
    def tenant_id(self) -> UUID:
        return self.version.tenant_id

    # ----------------------------------------------------------------- relationships
    def relationships(self, extraction: PaperExtraction | None) -> None:
        facts = self._facts(extraction)
        drafts = derive(facts)
        records = [self._relationship(draft) for draft in drafts]
        self.uow.graph.add_relationships([record for record, _ in records])
        self.uow.extraction.add_links(
            "relationship_evidence", [link for _, links in records for link in links]
        )
        for (record, _), draft in zip(records, drafts, strict=True):
            if draft.accepted:
                self.uow.graph.update_relationship_status(
                    record, ReviewStatus.MACHINE_VERIFIED, None
                )
                self.report.machine_verified += 1
        self.report.relationships = len(records)

    def _relationship(self, draft: RelationshipDraft) -> tuple[Relationship, list[EvidenceLink]]:
        record = Relationship(
            id=new_id(), tenant_id=self.tenant_id, workspace_id=self.workspace_id,
            subject_type=draft.subject_type, subject_id=draft.subject_id,
            predicate=draft.predicate, object_type=draft.object_type, object_id=draft.object_id,
            qualifiers=dict(draft.qualifiers), basis=draft.basis,
            inference_rule=draft.inference_rule,
            inference_inputs=dict(draft.inference_inputs) if draft.inference_inputs else None,
            reviewer_id=None, extraction_run_id=self.run.id, origin=Origin.EXTRACTED,
            review_status=ReviewStatus.PROPOSED, superseded_by_id=None,
            paper_version_id=self.version.id, derivation=draft.derivation,
            created_at=self.now, created_by=None,
        )  # fmt: skip
        links = [
            EvidenceLink(
                id=new_id(), tenant_id=self.tenant_id, workspace_id=self.workspace_id,
                owner_id=record.id, evidence_span_id=evidence.span_id,
                evidence_role=evidence.role, verification_status=evidence.status,
                verification_details={"derived_by": draft.derivation,
                                       "status_from": "the item the relationship restates"},
                verifier_kind=evidence.verifier_kind
                if evidence.status is not VerificationStatus.UNVERIFIED else None,
                verifier_id=evidence.verifier_id, verifier_version=evidence.verifier_version,
                verifier_score=None,
                checked_at=self.now if evidence.status is not VerificationStatus.UNVERIFIED
                else None,
                created_at=self.now, created_by=None,
            )
            for evidence in draft.evidence
        ]  # fmt: skip
        return record, links

    def _facts(self, extraction: PaperExtraction | None) -> VersionFacts:
        uow, run = self.uow, self.run
        merged = uow.graph.merged_entities(self.workspace_id)
        mentions = [
            m for m in uow.graph.mentions_of([self.version.id]) if m.extraction_run_id == run.id
        ]
        experiments = [
            e for e in uow.extraction.list_experiments(self.workspace_id, self.version.id)
            if e.extraction_run_id == run.id
        ]  # fmt: skip
        results = [
            r for r in uow.extraction.list_results(self.workspace_id, self.version.id)
            if r.extraction_run_id == run.id
        ]  # fmt: skip
        ids = {final_entity(m.entity_id, merged) for m in mentions}
        for result in results:
            ids.add(final_entity(result.metric_entity_id, merged))
            if result.subject_entity_id is not None:
                ids.add(final_entity(result.subject_entity_id, merged))
        authors = self._authors(merged)
        ids.update(author.researcher_entity_id for author in authors)
        stored = uow.extraction.get_entities(ids)
        aliases = uow.graph.aliases_of(ids)
        entities = {
            entity.id: EntityFact(entity.id, entity.entity_type, entity.canonical_name,
                                  tuple(aliases.get(entity.id, ())))
            for entity in stored.values()
        }  # fmt: skip
        spans_by_entity: dict[UUID, list[UUID]] = {}
        for mention in mentions:
            spans_by_entity.setdefault(final_entity(mention.entity_id, merged), []).append(
                mention.evidence_span_id
            )
        introduced: dict[UUID, UUID] = {}
        for extracted in extraction.entities if extraction else []:
            if not extracted.introduced_by_paper:
                continue
            key = name_key(extracted.name)
            for mention in mentions:
                entity = entities.get(final_entity(mention.entity_id, merged))
                if (
                    entity
                    and name_key(mention.surface_text) == key
                    and (entity.entity_type.value == extracted.entity_type)
                ):
                    introduced.setdefault(entity.id, mention.evidence_span_id)
                    break
        conditions = {
            c.condition_set_id: c
            for c in uow.extraction.list_conditions(
                [e.condition_set_id for e in experiments if e.condition_set_id]
            )
            if c.key == "dataset" and c.value_text
        }
        links = uow.extraction.list_links("result_evidence", [r.id for r in results])
        by_result: dict[UUID, list[LinkFact]] = {}
        for link in links:
            by_result.setdefault(link.owner_id, []).append(
                LinkFact(link.evidence_span_id, link.verification_status, link.verifier_kind,
                         link.verifier_id, link.verifier_version)
            )  # fmt: skip
        return VersionFacts(
            paper_id=self.version.paper_id,
            paper_version_id=self.version.id,
            entities=entities,
            mentions={k: tuple(v) for k, v in spans_by_entity.items()},
            introduced=introduced,
            experiments=[
                ExperimentFact(
                    e.id,
                    e.label,
                    conditions[e.condition_set_id].id if e.condition_set_id in conditions else None,
                    conditions[e.condition_set_id].value_text
                    if e.condition_set_id in conditions
                    else None,
                )
                for e in experiments
            ],
            results=[
                ResultFact(
                    r.id,
                    r.experiment_id,
                    final_entity(r.subject_entity_id, merged) if r.subject_entity_id else None,
                    final_entity(r.metric_entity_id, merged),
                    r.review_status,
                    tuple(by_result.get(r.id, ())),
                )
                for r in results
            ],
            authors=authors,
        )

    def _authors(self, merged: dict[UUID, UUID]) -> list[AuthorFact]:
        facts: list[AuthorFact] = []
        for author in self.uow.graph.authors_of(self.version.paper_id)[:MAX_AUTHORS]:
            entity_id = author.researcher_entity_id
            if entity_id is None:
                entity_id = self._researcher(author.name_text)
                if entity_id is None:
                    continue
                self.uow.graph.link_author(author.id, entity_id)
            span = self._title_page_span(author.name_text)
            facts.append(
                AuthorFact(author.id, final_entity(entity_id, merged), author.name_text,
                           span.id if span else None)
            )  # fmt: skip
        return facts

    def _researcher(self, name: str) -> UUID | None:
        """The researcher entity of a name: an existing one, or a new one. Ambiguous: none."""
        key = name_key(name)
        if not key:
            return None
        found = self.uow.extraction.find_entities(self.workspace_id, EntityType.RESEARCHER, key)
        if len(found) > 1:
            return None
        if found:
            return found[0].id
        entity = Entity(
            id=new_id(), tenant_id=self.tenant_id, workspace_id=self.workspace_id,
            entity_type=EntityType.RESEARCHER, canonical_name=name.strip()[:300],
            description=None, status=EntityStatus.ACTIVE, merged_into_id=None,
            created_at=self.now, created_by=None,
        )  # fmt: skip
        self.uow.extraction.add_entity(entity)
        return entity.id

    # ------------------------------------------------------------------------- spans
    @property
    def locator(self) -> QuoteLocator | None:
        if self._locator is None and self.document is not None:
            self._locator = QuoteLocator(self.document)
        return self._locator

    def _span(self, match: TextMatch, kind: SpanKind) -> EvidenceSpan | None:
        if self.parse_run is None or self.document is None:
            return None
        section = self.document.section_at(match.char_start)
        if self._section_ids is None:
            self._section_ids = {
                s.ordinal: s.id for s in self.uow.library.list_sections(self.parse_run.id)
            }
        section_ids = self._section_ids
        span = EvidenceSpan.create(
            parse_run=self.parse_run, span_kind=kind, page_start=match.page_start,
            page_end=match.page_end, exact_text=match.exact_text,
            char_start=match.char_start, char_end=match.char_end,
            bounding_boxes=match.bounding_boxes,
            section_id=section_ids.get(section.ordinal) if section else None,
            page_count=self.parse_run.page_count, created_at=self.now, created_by=None,
        )  # fmt: skip
        self.uow.library.add_span(span)
        return span

    def _title_page_span(self, name: str) -> EvidenceSpan | None:
        """The author's name as printed on the first page, before the first section heading.

        The parser keeps the title block as a front-matter section without a heading, so the
        body starts at the first section that has one.
        """
        if self.document is None or self.locator is None or not self.document.pages:
            return None
        first = self.document.pages[0]
        body = min(
            (s.text_start for s in self.document.sections if s.heading),
            default=first.text_end,
        )
        start = self.document.text.find(name.strip(), first.text_start, min(first.text_end, body))
        if start < 0 or not name.strip():
            return None
        return self._span(
            self.locator.locate_range(start, start + len(name.strip())), SpanKind.TEXT
        )

    # --------------------------------------------------------------------- citations
    def citations(self) -> None:
        assert self.document is not None  # noqa: S101 - checked by the caller
        if self.uow.graph.citations_of([self.version.id]):
            return  # the reference list of this version was read before
        entries = read_references(self.document)
        if not entries or self.locator is None:
            return
        candidates = self._candidates(exclude=self.version.paper_id)
        mentions_by_entry: dict[int, list[tuple[int, int]]] = {}
        for mention in find_citations_in_text(self.document, entries):
            mentions_by_entry.setdefault(mention.entry_ordinal, []).append(
                (mention.char_start, mention.char_end)
            )
        citations: list[Citation] = []
        mentions: list[CitationMention] = []
        sentence_spans: dict[tuple[int, int], EvidenceSpan | None] = {}
        for entry in entries:
            entry_span = self._span(
                self.locator.locate_range(entry.char_start, entry.char_end),
                SpanKind.REFERENCE_ENTRY,
            )
            resolution = resolve_entry(entry, candidates)
            citation = Citation(
                id=new_id(), tenant_id=self.tenant_id, workspace_id=self.workspace_id,
                citing_paper_version_id=self.version.id, ordinal=entry.ordinal,
                raw_reference_text=entry.text[:4000], parsed_reference=entry.parsed(),
                resolved_paper_id=resolution.paper_id if resolution else None,
                reference_entry_span_id=entry_span.id if entry_span else None,
                label=entry.label, resolution=resolution.as_json() if resolution else None,
                derivation=READER_VERSION, created_at=self.now, created_by=None,
            )  # fmt: skip
            citations.append(citation)
            for start, end in mentions_by_entry.get(entry.ordinal, []):
                if (start, end) not in sentence_spans:
                    sentence_spans[(start, end)] = self._span(
                        self.locator.locate_range(start, end), SpanKind.TEXT
                    )
                span = sentence_spans[(start, end)]
                if span is not None:
                    mentions.append(
                        CitationMention(
                            id=new_id(), tenant_id=self.tenant_id,
                            workspace_id=self.workspace_id, citation_id=citation.id,
                            evidence_span_id=span.id, created_at=self.now, created_by=None,
                        )
                    )  # fmt: skip
        self.uow.graph.add_citations(citations, mentions)
        self.report.citations = len(citations)
        self.report.citations_resolved = sum(1 for c in citations if c.resolved_paper_id)
        self.report.citation_mentions = len(mentions)

    def _candidates(
        self, *, exclude: UUID | None = None, only: UUID | None = None
    ) -> list[CandidatePaper]:
        papers: dict[UUID, str] = {}
        offset = 0
        while True:
            page = self.uow.library.list_papers(self.workspace_id, 500, offset)
            for paper in page:
                if paper.id != exclude and (only is None or paper.id == only):
                    papers[paper.id] = paper.title
            if len(page) < 500:
                break
            offset += 500
        identifiers = self.uow.library.identifiers_of(list(papers))
        return candidates_from(
            papers,
            {pid: [(i.scheme.value, i.value) for i in found] for pid, found in identifiers.items()},
        )

    def resolve_elsewhere(self) -> None:
        """Earlier citations, in other papers, that cite this paper."""
        candidates = self._candidates(only=self.version.paper_id)
        if not candidates:
            return
        resolved: list[UUID] = []
        for citation in self.uow.graph.unresolved_citations(self.workspace_id):
            if citation.citing_paper_version_id == self.version.id:
                continue
            resolution = resolve_entry(_entry_of(citation), candidates)
            if resolution is not None and self.uow.graph.resolve_citation(
                citation, resolution.paper_id, resolution.as_json()
            ):
                resolved.append(citation.id)
        self.report.resolved_elsewhere = len(resolved)
        self.report.papers.update(self.uow.graph.citing_papers(resolved))


def _entry_of(citation: Citation) -> ReferenceEntry:
    parsed = citation.parsed_reference or {}
    year = parsed.get("year")
    return ReferenceEntry(
        ordinal=citation.ordinal or 0, label=citation.label, number=None, char_start=0,
        char_end=len(citation.raw_reference_text), text=citation.raw_reference_text,
        doi=parsed.get("doi"), arxiv_id=parsed.get("arxiv_id"),
        year=int(year) if isinstance(year, int) else None,
    )  # fmt: skip
