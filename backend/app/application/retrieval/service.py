"""Retrieval over a project's papers: plan, search, fuse, deduplicate, rerank (workflow B).

A project's corpus is the papers selected into it (``project_papers``); the index is filtered to
those papers by the backend (ADR-007). The index returns chunk identifiers only. Chunk text is
read from PostgreSQL in the caller's tenant-scoped transaction, so a point that should not be
visible resolves to nothing and is dropped.
"""

import hashlib
import json
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.application.access import Clock, open_workspace, utc_now
from app.application.graph.retrieval import GraphLeads, find_leads
from app.application.ports import (
    ChunkIndex,
    Embedder,
    QueryPlanner,
    Reranker,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.graph.linking import LINKER_VERSION
from app.domain.identity.models import Principal, Project
from app.domain.identity.policy import Permission
from app.domain.research.planning import Intent, PaperRef, QueryPlan, SubQuery
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import (
    DocumentChunk,
    IndexFilter,
    IndexQuery,
    IndexScope,
    RetrievalMode,
)
from app.domain.retrieval.records import RunRecord
from app.domain.vocabulary import ChunkType

RRF_K = 60
MAX_TOP_K = 50
MAX_QUESTION_LENGTH = 2000


@dataclass(frozen=True, slots=True)
class RetrievalSettings:
    default_mode: RetrievalMode = RetrievalMode.HYBRID
    top_k: int = 10
    # Candidates fetched per search before fusion, deduplication and reranking.
    candidates: int = 50
    chunker_version: str = ""


@dataclass(frozen=True, slots=True)
class Corpus:
    """What a question is asked over: the project's papers and what of them is indexed."""

    papers: tuple[PaperRef, ...]
    # (paper, paper version, parse run) of every indexed paper version in scope.
    indexed: tuple[tuple[UUID, UUID, UUID], ...]
    snapshot_id: str

    @property
    def paper_ids(self) -> frozenset[UUID]:
        return frozenset(paper.paper_id for paper in self.papers)

    def title(self, paper_id: UUID) -> str:
        return next((p.title for p in self.papers if p.paper_id == paper_id), "")

    def retraction_status(self, paper_id: UUID) -> str:
        """Shown with every citation of the paper (Evidence Policy §8, rule 6)."""
        return next((p.retraction_status for p in self.papers if p.paper_id == paper_id), "none")

    def as_json(self) -> dict[str, Any]:
        return {
            "corpus_snapshot_id": self.snapshot_id,
            "papers_in_scope": len(self.papers),
            "paper_versions_indexed": len(self.indexed),
            "papers_indexed": len({paper for paper, _, _ in self.indexed}),
        }


@dataclass(frozen=True, slots=True)
class SearchHit:
    rank: int
    retrieval_score: float
    rerank_score: float | None
    chunk: DocumentChunk
    paper_id: UUID
    paper_title: str
    version_label: str


@dataclass(frozen=True, slots=True)
class Retrieved:
    hits: list[SearchHit]
    plan: QueryPlan
    mode: RetrievalMode
    candidates_considered: int
    duplicates_removed: int
    reranker: str | None = None
    notes: dict[str, Any] = field(default_factory=dict)

    def as_json(self) -> dict[str, Any]:
        return {
            "mode": self.mode.value,
            "plan": self.plan.as_json(),
            "candidates_considered": self.candidates_considered,
            "duplicates_removed": self.duplicates_removed,
            "reranker": self.reranker,
            "hits": [
                {
                    "rank": hit.rank,
                    "chunk_id": str(hit.chunk.id),
                    "paper_version_id": str(hit.chunk.paper_version_id),
                    "retrieval_score": hit.retrieval_score,
                    "rerank_score": hit.rerank_score,
                }
                for hit in self.hits
            ],
        }


@dataclass(frozen=True, slots=True)
class SearchOutcome:
    run: RunRecord
    retrieved: Retrieved
    corpus: Corpus


def check_question(question: str) -> str:
    text = question.strip()
    if not text:
        raise InvalidInputError("the question must not be empty")
    if len(text) > MAX_QUESTION_LENGTH:
        raise InvalidInputError(f"the question is longer than {MAX_QUESTION_LENGTH} characters")
    if "\x00" in text:
        raise InvalidInputError("the question must not contain NUL characters")
    return text


def _fuse(hybrid: Sequence[UUID], graph: Sequence[UUID]) -> list[tuple[UUID, float]]:
    """Reciprocal rank fusion of the text ranking and the graph's evidence ranking."""
    fused: dict[UUID, float] = {}
    for ranking in (hybrid, graph):
        for rank, chunk in enumerate(ranking, start=1):
            fused[chunk] = fused.get(chunk, 0.0) + 1.0 / (RRF_K + rank)
    return sorted(fused.items(), key=lambda item: (-item[1], str(item[0])))


def _overlaps(first: DocumentChunk, second: DocumentChunk) -> bool:
    """Two text chunks of one parse run that share most of the shorter one."""
    if first.parse_run_id != second.parse_run_id:
        return False
    a0, a1, b0, b1 = first.char_start, first.char_end, second.char_start, second.char_end
    if a0 is None or a1 is None or b0 is None or b1 is None:
        return False
    return min(a1, b1) - max(a0, b0) > 0.5 * min(a1 - a0, b1 - b0)


class RetrievalService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        embedder: Embedder,
        index: ChunkIndex,
        planner: QueryPlanner,
        *,
        reranker: Reranker | None = None,
        sparse: Bm25Encoder | None = None,
        settings: RetrievalSettings | None = None,
        versions: dict[str, Any] | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._embedder = embedder
        self._index = index
        self._planner = planner
        self._reranker = reranker
        self._sparse = sparse or Bm25Encoder()
        self._settings = settings or RetrievalSettings()
        self._versions = versions or {}
        self._clock = clock

    @property
    def settings(self) -> RetrievalSettings:
        return self._settings

    def versions(self) -> dict[str, Any]:
        return {
            **self._versions,
            "planner": self._planner.name,
            "reranker": self._reranker.name if self._reranker else None,
            "fusion": f"rrf-{RRF_K}",
            "graph_linker": LINKER_VERSION,
        }

    # ------------------------------------------------------------------------ corpus
    @staticmethod
    def project(uow: UnitOfWork, workspace_id: UUID, project_id: UUID) -> Project:
        project = uow.identity.get_project(workspace_id, project_id)
        if project is None:
            raise NotFoundError("project", project_id)
        return project

    def corpus(self, uow: UnitOfWork, workspace_id: UUID, project_id: UUID) -> Corpus:
        papers = uow.identity.list_project_papers(project_id)
        ids = [paper.id for paper in papers]
        identifiers = uow.library.identifiers_of(ids)
        indexed = uow.retrieval.indexed_parse_runs(
            workspace_id, ids, self._settings.chunker_version
        )
        canonical = json.dumps(
            [self._index.collection, [[str(v), str(r)] for _, v, r in indexed]],
            separators=(",", ":"),
        )
        return Corpus(
            papers=tuple(
                PaperRef(
                    paper.id,
                    paper.title,
                    tuple(identifier.value for identifier in identifiers.get(paper.id, [])),
                    paper.retraction_status.value,
                )
                for paper in papers
            ),
            indexed=tuple(indexed),
            snapshot_id=hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:32],
        )

    # --------------------------------------------------------------------- retrieval
    def retrieve(
        self,
        uow: UnitOfWork,
        scope: IndexScope,
        corpus: Corpus,
        question: str,
        *,
        mode: RetrievalMode | None = None,
        top_k: int | None = None,
        paper_ids: Collection[UUID] | None = None,
        use_planner: bool = True,
        use_reranker: bool = True,
        use_graph: bool = False,
    ) -> Retrieved:
        """The best passages for ``question`` among the corpus papers.

        ``mode`` forces a retrieval mode; without it the plan decides. ``paper_ids`` narrows the
        search further and can never widen it beyond the corpus. ``use_graph`` adds the
        passages the knowledge graph connects to the papers and entities the question names
        (configuration D); without such names it changes nothing.
        """
        limit = top_k or self._settings.top_k
        if not 1 <= limit <= MAX_TOP_K:
            raise InvalidInputError(f"top_k must be 1..{MAX_TOP_K}")
        allowed = corpus.paper_ids
        if paper_ids is not None:
            unknown = set(paper_ids) - allowed
            if unknown:
                raise InvalidInputError("paper_ids names a paper that is not in this project")
            allowed = frozenset(paper_ids)

        default = mode or self._settings.default_mode
        plan = (
            self._planner.plan(question, corpus.papers, default)
            if use_planner
            else QueryPlan(Intent.CORPUS, default, (SubQuery(question),), (), "none")
        )
        chosen = mode or plan.mode
        if not allowed:
            return Retrieved([], plan, chosen, 0, 0)

        fused: dict[UUID, float] = {}
        single: dict[UUID, float] = {}
        for query in plan.queries:
            papers = allowed if query.paper_ids is None else allowed & query.paper_ids
            if not papers:
                continue
            hits = self._index.search(
                scope,
                IndexQuery(
                    mode=chosen,
                    limit=self._settings.candidates,
                    dense=self._embedder.embed_query(query.text)
                    if chosen is not RetrievalMode.KEYWORD
                    else None,
                    sparse=self._sparse.query(query.text)
                    if chosen is not RetrievalMode.DENSE
                    else None,
                    where=IndexFilter(paper_ids=papers),
                    candidates=self._settings.candidates,
                ),
            )
            for rank, hit in enumerate(hits, start=1):
                fused[hit.chunk_id] = fused.get(hit.chunk_id, 0.0) + 1.0 / (RRF_K + rank)
                single[hit.chunk_id] = hit.score
        # With one search the index's own score is kept; several are fused by reciprocal rank.
        scores = single if len(plan.queries) == 1 else fused
        ordered = sorted(scores.items(), key=lambda item: (-item[1], str(item[0])))
        notes: dict[str, Any] = {}
        if use_graph:
            leads = find_leads(uow, scope.workspace_id, corpus.papers, allowed, question)
            from_graph = self._graph_chunks(uow, leads)
            notes["graph"] = {**leads.as_json(), "chunks": len(from_graph)}
            if from_graph:
                ordered = _fuse([chunk for chunk, _ in ordered], from_graph)

        chunks = uow.retrieval.get_chunks(scope.workspace_id, [chunk for chunk, _ in ordered])
        kept: list[tuple[DocumentChunk, float]] = []
        duplicates = 0
        seen_text: set[str] = set()
        for chunk_id, score in ordered:
            chunk = chunks.get(chunk_id)
            if chunk is None:
                continue  # a point without a chunk the caller can read
            if chunk.content_hash in seen_text or any(
                chunk.chunk_type is ChunkType.TEXT and _overlaps(chunk, other) for other, _ in kept
            ):
                duplicates += 1
                continue
            seen_text.add(chunk.content_hash)
            kept.append((chunk, score))

        reranked: list[tuple[DocumentChunk, float, float | None]]
        reranker = self._reranker if use_reranker else None
        if reranker is not None and kept:
            relevance = reranker.scores(question, [chunk.text for chunk, _ in kept])
            order = sorted(range(len(kept)), key=lambda i: (-relevance[i], i))
            reranked = [(kept[i][0], kept[i][1], relevance[i]) for i in order]
        else:
            reranked = [(chunk, score, None) for chunk, score in kept]

        top = reranked[:limit]
        labels = uow.retrieval.version_labels({chunk.paper_version_id for chunk, _, _ in top})
        hits_out: list[SearchHit] = []
        for rank, (chunk, score, relevance_score) in enumerate(top, start=1):
            paper_id, label = labels[chunk.paper_version_id]
            hits_out.append(
                SearchHit(
                    rank=rank,
                    retrieval_score=round(score, 6),
                    rerank_score=relevance_score,
                    chunk=chunk,
                    paper_id=paper_id,
                    paper_title=corpus.title(paper_id),
                    version_label=label,
                )
            )
        return Retrieved(
            hits=hits_out,
            plan=plan,
            mode=chosen,
            candidates_considered=len(ordered),
            duplicates_removed=duplicates,
            reranker=reranker.name if reranker else None,
            notes=notes,
        )

    def _graph_chunks(self, uow: UnitOfWork, leads: GraphLeads) -> list[UUID]:
        """The chunks holding the graph's evidence spans, in the order of the leads."""
        found = uow.retrieval.chunks_for_spans(
            [span for span, _ in leads.spans], self._settings.chunker_version
        )
        ordered: dict[UUID, None] = {}
        for span, _ in leads.spans:
            if span in found:
                ordered.setdefault(found[span])
        return list(ordered)

    # ---------------------------------------------------------------------- use case
    def search(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        query: str,
        mode: RetrievalMode | None = None,
        top_k: int | None = None,
        paper_ids: Sequence[UUID] | None = None,
        use_graph: bool = False,
    ) -> SearchOutcome:
        """Search a project's papers and record the retrieval run."""
        question = check_question(query)
        scope = IndexScope(principal.tenant_id, workspace_id)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self.project(uow, workspace_id, project_id)
            corpus = self.corpus(uow, workspace_id, project_id)
            started = self._clock()
            retrieved = self.retrieve(
                uow,
                scope,
                corpus,
                question,
                mode=mode,
                top_k=top_k,
                paper_ids=paper_ids,
                use_graph=use_graph,
            )
            run = RunRecord.start(
                tenant_id=principal.tenant_id,
                workspace_id=workspace_id,
                project_id=project_id,
                configuration={
                    "requested_mode": mode.value if mode else None,
                    "top_k": top_k or self._settings.top_k,
                    "candidates": self._settings.candidates,
                    "use_graph": use_graph,
                },
                inputs={
                    "query": question,
                    "paper_ids": [str(p) for p in paper_ids] if paper_ids is not None else None,
                },
                versions=self.versions(),
                now=started,
                created_by=principal.user_id,
            ).succeeded(
                {**retrieved.as_json(), **retrieved.notes, "coverage": corpus.as_json()},
                self._clock(),
            )
            uow.retrieval.add_run("retrieval", run)
        return SearchOutcome(run, retrieved, corpus)
