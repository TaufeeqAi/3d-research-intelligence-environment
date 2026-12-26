"""Searching a project's papers for evidence against statements (Evidence Policy rule C7).

For each statement the search retrieves passages from the same papers an answer or hypothesis
was built from, leaves out the passages already cited in its support, and asks a judge which of
the rest may contradict or qualify it. Every quote the judge returns is located in its passage
by code, under the same rules as a citation, before it is reported; one that cannot be located
is counted and dropped. The outcome is reported either way: a statement for which nothing was
found says "none found in the searched scope", which is not evidence that nothing exists.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.ports import CounterEvidenceJudge, TaskModels, UnitOfWorkFactory
from app.application.research.locating import Located, StoreFactory, load_sources, locate
from app.application.retrieval.service import Corpus, RetrievalService
from app.domain.ai.budget import TokenBudget
from app.domain.identity.models import Principal
from app.domain.library.models import EvidenceSpan
from app.domain.research.counterevidence import (
    NONE_FOUND,
    CounterOutcome,
    JudgeIdentity,
    Relation,
)
from app.domain.research.models import Passage
from app.domain.retrieval.models import IndexScope

SCOPE = (
    "Only the indexed papers of this project were searched for counter-evidence; no other "
    "literature was searched."
)
MAX_QUERIES = 12


@dataclass(frozen=True, slots=True)
class CounterSettings:
    top_k: int = 8
    max_findings: int = 3
    # For all the statements of one search together.
    token_budget: int = 120_000


@dataclass(frozen=True, slots=True)
class CounterQuery:
    """One statement to search against, and the chunks already cited in its support."""

    key: str
    text: str
    exclude: frozenset[UUID] = frozenset()


@dataclass(slots=True)
class CounterFindingLocated:
    relation: Relation
    reason: str
    located: Located


@dataclass(slots=True)
class QueryOutcome:
    query: CounterQuery
    passages_considered: int
    findings: list[CounterFindingLocated] = field(default_factory=list)
    unlocated: list[dict[str, str]] = field(default_factory=list)


@dataclass(slots=True)
class CounterSearch:
    judge: JudgeIdentity
    outcomes: list[QueryOutcome]
    papers_searched: int
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate_usd: Decimal | None = None

    @property
    def found(self) -> int:
        return sum(len(outcome.findings) for outcome in self.outcomes)

    def spans(self) -> Iterator[EvidenceSpan]:
        for outcome in self.outcomes:
            for finding in outcome.findings:
                yield finding.located.span

    def summary(self) -> str:
        """The outcome in one sentence, shown with the scope."""
        if not self.found:
            return NONE_FOUND
        passages = "passage" if self.found == 1 else "passages"
        return f"{self.found} {passages} may contradict or qualify what was searched for."

    def as_json(self, span_ids: Mapping[UUID, UUID], corpus: Corpus) -> dict[str, Any]:
        """The outcome as it is stored, with the ids of the stored spans."""
        return {
            "status": "completed",
            "judge": self.judge.as_json(),
            "scope": SCOPE,
            "papers_searched": self.papers_searched,
            "summary": self.summary(),
            "searches": [
                {
                    "key": outcome.query.key,
                    "statement": outcome.query.text,
                    "status": "found" if outcome.findings else "none_found",
                    "note": None if outcome.findings else NONE_FOUND,
                    "passages_considered": outcome.passages_considered,
                    "findings": [
                        _finding_json(finding, span_ids, corpus) for finding in outcome.findings
                    ],
                    "unlocated": len(outcome.unlocated),
                }
                for outcome in self.outcomes
            ],
            "usage": {
                "input_tokens": self.input_tokens,
                "output_tokens": self.output_tokens,
                "cost_estimate_usd": str(self.cost_estimate_usd)
                if self.cost_estimate_usd is not None
                else None,
            },
        }


def _finding_json(
    finding: CounterFindingLocated, span_ids: Mapping[UUID, UUID], corpus: Corpus
) -> dict[str, Any]:
    located = finding.located
    span, passage = located.span, located.passage
    return {
        "relation": finding.relation.value,
        "reason": finding.reason,
        "span_id": str(span_ids.get(span.id, span.id)),
        "passage": passage.key,
        "paper_id": str(passage.paper_id),
        "paper_title": passage.paper_title,
        "paper_version_id": str(span.paper_version_id),
        "version_label": passage.version_label,
        "retraction_status": corpus.retraction_status(passage.paper_id),
        "section": passage.chunk.heading_text,
        "page_start": span.page_start,
        "page_end": span.page_end,
        "exact_text": span.exact_text,
        "display_text": located.evidence_text,
    }


class CounterEvidenceSearch:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        retrieval: RetrievalService,
        judge: CounterEvidenceJudge,
        *,
        settings: CounterSettings | None = None,
        clock: Clock = utc_now,
        models: TaskModels | None = None,
    ) -> None:
        """``judge`` is the deployment's own; ``models``, when given, chooses per workspace
        instead (ADR-027)."""
        self._uow = uow
        self._stores = stores
        self._retrieval = retrieval
        self._judge = judge
        self._models = models
        self._settings = settings or CounterSettings()
        self._clock = clock

    @property
    def identity(self) -> JudgeIdentity:
        return self._judge.identity

    def search(
        self,
        principal: Principal,
        workspace_id: UUID,
        corpus: Corpus,
        queries: Sequence[CounterQuery],
        *,
        paper_ids: Collection[UUID] | None = None,
    ) -> CounterSearch:
        """Search for each query; a provider failure raises (IngestionFailure)."""
        queries = list(queries)[:MAX_QUERIES]
        scope = IndexScope(principal.tenant_id, workspace_id)
        judge = (
            self._models.counter_judge(principal.tenant_id, workspace_id)
            if self._models is not None
            else self._judge
        )
        settings = self._settings
        gathered: list[tuple[CounterQuery, list[Passage]]] = []
        with self._uow.begin(principal.tenant_id) as uow:
            for query in queries:
                retrieved = self._retrieval.retrieve(
                    uow,
                    scope,
                    corpus,
                    query.text,
                    top_k=min(50, settings.top_k + len(query.exclude)),
                    paper_ids=paper_ids,
                    use_planner=False,
                )
                passages = [
                    Passage(
                        key=f"C{hit.rank}",
                        chunk=hit.chunk,
                        paper_id=hit.paper_id,
                        paper_title=hit.paper_title,
                        version_label=hit.version_label,
                        rank=hit.rank,
                        score=hit.retrieval_score,
                    )
                    for hit in retrieved.hits
                    if hit.chunk.id not in query.exclude
                ][: settings.top_k]
                gathered.append((query, passages))

        # The judge runs outside any transaction: a model call can take a while.
        budget = TokenBudget(settings.token_budget, "the search for counter-evidence")
        judged: list[tuple[CounterQuery, list[Passage], CounterOutcome]] = [
            (
                query,
                passages,
                judge.judge(query.text, passages, max_findings=settings.max_findings, budget=budget)
                if passages
                else CounterOutcome(()),
            )
            for query, passages in gathered
        ]
        wanted = {
            passage.chunk.parse_run_id
            for _, passages, outcome in judged
            for passage in passages
            if any(f.passage_key == passage.key for f in outcome.findings)
        }
        sources = load_sources(self._uow, self._stores, principal.tenant_id, workspace_id, wanted)
        now = self._clock()
        search = CounterSearch(
            judge=judge.identity,
            outcomes=[],
            papers_searched=len(
                {paper for paper, _, _ in corpus.indexed}
                & (set(paper_ids) if paper_ids is not None else corpus.paper_ids)
            ),
        )
        for query, passages, outcome in judged:
            by_key = {passage.key: passage for passage in passages}
            result = QueryOutcome(query, len(passages))
            for finding in outcome.findings[: settings.max_findings]:
                passage = by_key.get(finding.passage_key)
                if passage is None:
                    result.unlocated.append(
                        {"passage": finding.passage_key, "reason": "unknown_passage"}
                    )
                    continue
                found = locate(
                    sources.get(passage.chunk.parse_run_id), passage, finding.quote, now, principal
                )
                if isinstance(found, str):
                    result.unlocated.append({"passage": passage.key, "reason": found})
                    continue
                result.findings.append(
                    CounterFindingLocated(finding.relation, finding.reason, found)
                )
            search.outcomes.append(result)
            search.input_tokens += outcome.input_tokens
            search.output_tokens += outcome.output_tokens
            if outcome.cost_estimate_usd is not None:
                search.cost_estimate_usd = (
                    search.cost_estimate_usd or Decimal(0)
                ) + outcome.cost_estimate_usd
        return search
