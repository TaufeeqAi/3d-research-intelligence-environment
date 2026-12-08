"""The retrieval comparison experiment, configurations A to D (Benchmark Specification §8).

A run takes gold questions and a project whose papers are ingested and indexed, retrieves for
every question under every configuration, and scores the ranked chunks against the gold spans
(Metric Definitions §6). The same questions, the same index and the same code path as a user's
search are used; only the retrieval mode differs, and D adds graph leads to C. The result is
stored as an evaluation run with the versions of everything that produced it.

Gold spans are aligned to the parse run the chunks were cut from: text spans by locating their
``exact_text``, table spans by their table label. A span that cannot be aligned, or whose paper
version is not in the project, is reported and counts as missed. It is never dropped, because a
benchmark that silently loses its hard items reports numbers nobody should trust.
"""

import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.library.documents import load_parse_output
from app.application.ports import BlobStore, UnitOfWork, UnitOfWorkFactory
from app.application.retrieval.service import Corpus, RetrievalService, check_question
from app.domain.common.errors import InvalidInputError
from app.domain.common.ids import new_id
from app.domain.documents.locate import QuoteLocator
from app.domain.evaluation.questions import TABLE_KINDS, GoldQuestion, GoldSpan
from app.domain.evaluation.retrieval_metrics import (
    METRICS,
    RANK_CUTOFF,
    AlignedSpan,
    QuestionScores,
    RankedChunk,
    paired_difference,
    percentile,
    score_question,
    summarize,
    value_tokens,
)
from app.domain.retrieval.models import IndexScope, RetrievalMode
from app.domain.retrieval.records import EvaluationRun
from app.domain.vocabulary import RunStatus

type StoreFactory = Callable[[UUID], BlobStore]

SUITE = "retrieval-baselines"
_COMPARED = ("recall@10", "mrr", f"ndcg@{RANK_CUTOFF}")


@dataclass(frozen=True, slots=True)
class RetrievalConfiguration:
    name: str
    mode: RetrievalMode
    description: str
    # The baselines search with the question as written, so that they compare retrieval
    # modes and nothing else.
    use_planner: bool = False
    use_reranker: bool = False
    use_graph: bool = False

    def as_json(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "mode": self.mode.value,
            "description": self.description,
            "use_planner": self.use_planner,
            "use_reranker": self.use_reranker,
            "use_graph": self.use_graph,
        }


BASELINES: tuple[RetrievalConfiguration, ...] = (
    RetrievalConfiguration("A", RetrievalMode.KEYWORD, "Keyword retrieval only (BM25)"),
    RetrievalConfiguration("B", RetrievalMode.DENSE, "Dense vector retrieval"),
    RetrievalConfiguration("C", RetrievalMode.HYBRID, "Hybrid: dense and sparse, fused by rank"),
)
GRAPH = RetrievalConfiguration(
    "D",
    RetrievalMode.HYBRID,
    "Hybrid fused with structured graph retrieval (citations and entity relations)",
    use_graph=True,
)
# Benchmark specification §8: the baselines, then the configurations each milestone adds.
CONFIGURATIONS: tuple[RetrievalConfiguration, ...] = (*BASELINES, GRAPH)


@dataclass(slots=True)
class _Alignment:
    spans: dict[str, list[AlignedSpan]]
    unaligned: list[dict[str, str]]
    missing_versions: list[str]


class RetrievalEvaluation:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        retrieval: RetrievalService,
        *,
        clock: Clock = utc_now,
        timer: Callable[[], float] = time.perf_counter,
        resamples: int = 1000,
    ) -> None:
        self._uow = uow
        self._stores = stores
        self._retrieval = retrieval
        self._clock = clock
        self._timer = timer
        self._resamples = resamples

    def run(
        self,
        tenant_id: UUID,
        workspace_id: UUID,
        project_id: UUID,
        questions: Sequence[GoldQuestion],
        *,
        benchmark: str,
        split: str | None = None,
        configurations: Sequence[RetrievalConfiguration] = CONFIGURATIONS,
        created_by: UUID | None = None,
    ) -> EvaluationRun:
        if not configurations:
            raise InvalidInputError("at least one retrieval configuration is needed")
        chosen = [
            question
            for question in questions
            if question.split != "retired" and (split is None or question.split == split)
        ]
        identifiers = [question.question_id for question in chosen]
        if len(set(identifiers)) != len(identifiers):
            raise InvalidInputError("question identifiers must be unique within a run")
        scored = [question for question in chosen if question.scored_for_retrieval]
        if not scored:
            raise InvalidInputError("no question with gold spans to score")
        for question in scored:
            check_question(question.question)

        started = self._clock()
        scope = IndexScope(tenant_id, workspace_id)
        results: dict[str, list[QuestionScores]] = {c.name: [] for c in configurations}
        latencies: dict[str, list[float]] = {c.name: [] for c in configurations}
        with self._uow.begin(tenant_id) as uow:
            self._retrieval.project(uow, workspace_id, project_id)
            corpus = self._retrieval.corpus(uow, workspace_id, project_id)
            alignment = self._align(uow, tenant_id, workspace_id, corpus, scored)
            for configuration in configurations:
                for question in scored:
                    before = self._timer()
                    retrieved = self._retrieval.retrieve(
                        uow,
                        scope,
                        corpus,
                        question.question,
                        mode=configuration.mode,
                        top_k=RANK_CUTOFF,
                        use_planner=configuration.use_planner,
                        use_reranker=configuration.use_reranker,
                        use_graph=configuration.use_graph,
                    )
                    latencies[configuration.name].append((self._timer() - before) * 1000.0)
                    ranked = [
                        RankedChunk(
                            paper_version_id=hit.chunk.paper_version_id,
                            char_start=hit.chunk.char_start,
                            char_end=hit.chunk.char_end,
                            table_id=hit.chunk.table_id,
                            text=hit.chunk.text,
                        )
                        for hit in retrieved.hits
                    ]
                    results[configuration.name].append(
                        score_question(
                            question.question_id, ranked, alignment.spans[question.question_id]
                        )
                    )

        outputs = self._report(scored, configurations, results, latencies, alignment, corpus)
        outputs["excluded_questions"] = [
            {"question_id": question.question_id, "reason": "no gold spans (negative answer)"}
            for question in chosen
            if not question.scored_for_retrieval
        ]
        now = self._clock()
        run = EvaluationRun(
            id=new_id(),
            tenant_id=tenant_id,
            suite=SUITE,
            status=RunStatus.SUCCEEDED,
            configuration={
                "configurations": [c.as_json() for c in configurations],
                "rank_cutoff": RANK_CUTOFF,
                "bootstrap_resamples": self._resamples,
            },
            inputs={
                "benchmark": benchmark,
                "benchmark_versions": sorted({q.benchmark_version for q in chosen}),
                "split": split,
                "workspace_id": str(workspace_id),
                "project_id": str(project_id),
                "question_ids": [question.question_id for question in scored],
            },
            outputs=outputs,
            versions=self._retrieval.versions(),
            error=None,
            started_at=started,
            finished_at=now,
            created_at=now,
            created_by=created_by,
        )
        with self._uow.begin(tenant_id) as uow:
            uow.retrieval.add_evaluation_run(run)
        return run

    # ----------------------------------------------------------------------- alignment
    def _align(
        self,
        uow: UnitOfWork,
        tenant_id: UUID,
        workspace_id: UUID,
        corpus: Corpus,
        questions: Sequence[GoldQuestion],
    ) -> _Alignment:
        """Place every gold span in the parse run that the index was built from."""
        store = self._stores(tenant_id)
        indexed = {version: parse_run for _, version, parse_run in corpus.indexed}
        versions: dict[str, UUID | None] = {}
        locators: dict[UUID, QuoteLocator | None] = {}
        tables: dict[UUID, dict[str, UUID]] = {}
        result = _Alignment({}, [], [])

        def version_of(span: GoldSpan) -> UUID | None:
            digest = span.paper_version.sha256
            if digest not in versions:
                found = uow.library.find_version_by_hash(workspace_id, digest)
                versions[digest] = found.id if found and found.id in indexed else None
                if versions[digest] is None:
                    result.missing_versions.append(
                        f"{span.paper_version.corpus_paper_id} ({span.paper_version.version_label})"
                    )
            return versions[digest]

        def locator_of(version_id: UUID) -> QuoteLocator | None:
            if version_id not in locators:
                parse_run = uow.library.get_parse_run(workspace_id, indexed[version_id])
                document = load_parse_output(store, parse_run)[0] if parse_run else None
                locators[version_id] = QuoteLocator(document) if document else None
                tables[version_id] = {
                    _label(table.label): table.id
                    for table in uow.library.list_tables(indexed[version_id])
                    if table.label
                }
            return locators[version_id]

        for question in questions:
            aligned: list[AlignedSpan] = []
            for span in question.gold_spans:
                relevance = question.relevance(span.span_id)
                counter = span.span_id in question.counterevidence_ids
                version_id = version_of(span)
                placed: AlignedSpan | None = None
                reason = "paper version not indexed in this project"
                if version_id is not None:
                    placed, reason = _place(
                        span, version_id, relevance, counter, locator_of(version_id), tables
                    )
                if placed is None:
                    result.unaligned.append(
                        {
                            "question_id": question.question_id,
                            "span_id": span.span_id,
                            "reason": reason,
                        }
                    )
                    # Kept without a size: it can never be hit and counts as missed.
                    placed = AlignedSpan(
                        span.span_id, version_id or UUID(int=0), relevance, counter
                    )
                aligned.append(placed)
            result.spans[question.question_id] = aligned
        return result

    # -------------------------------------------------------------------------- report
    def _report(
        self,
        questions: Sequence[GoldQuestion],
        configurations: Sequence[RetrievalConfiguration],
        results: Mapping[str, Sequence[QuestionScores]],
        latencies: Mapping[str, Sequence[float]],
        alignment: _Alignment,
        corpus: Corpus,
    ) -> dict[str, Any]:
        by_id = {question.question_id: question for question in questions}
        report: dict[str, Any] = {
            "questions_scored": len(questions),
            "gold_spans": sum(len(question.gold_spans) for question in questions),
            "coverage": corpus.as_json(),
            "alignment": {
                "unaligned_spans": alignment.unaligned,
                "missing_paper_versions": sorted(set(alignment.missing_versions)),
            },
            "configurations": {},
            "comparisons": [],
        }
        for configuration in configurations:
            scores = results[configuration.name]
            slices: dict[str, dict[str, Any]] = {"category": {}, "difficulty_tag": {}}
            for kind, keys in (
                ("category", lambda q: [q.category]),
                ("difficulty_tag", lambda q: q.difficulty_tags),
            ):
                names = sorted({key for question in questions for key in keys(question)})
                for name in names:
                    members = [s for s in scores if name in keys(by_id[s.question_id])]
                    slices[kind][name] = summarize(members, resamples=self._resamples)
            timings = latencies[configuration.name]
            report["configurations"][configuration.name] = {
                **configuration.as_json(),
                "metrics": summarize(scores, resamples=self._resamples),
                "slices": slices,
                "latency_ms": {
                    "p50": _rounded(percentile(timings, 0.5)),
                    "p95": _rounded(percentile(timings, 0.95)),
                },
                "questions": [score.as_json() for score in scores],
            }
        for position, baseline in enumerate(configurations):
            for candidate in configurations[position + 1 :]:
                deltas: dict[str, Any] = {}
                for metric in _COMPARED:
                    assert metric in METRICS  # noqa: S101 - a typo here must not pass silently
                    old = [score.value(metric) or 0.0 for score in results[baseline.name]]
                    new = [score.value(metric) or 0.0 for score in results[candidate.name]]
                    estimate = paired_difference(old, new, resamples=self._resamples)
                    deltas[metric] = estimate.as_json() if estimate else None
                report["comparisons"].append(
                    {"baseline": baseline.name, "candidate": candidate.name, "difference": deltas}
                )
        return report


def _label(value: str) -> str:
    return " ".join(value.casefold().replace(":", " ").split())


def _place(
    span: GoldSpan,
    version_id: UUID,
    relevance: int,
    counterevidence: bool,
    locator: QuoteLocator | None,
    tables: Mapping[UUID, Mapping[str, UUID]],
) -> tuple[AlignedSpan | None, str]:
    if span.span_kind in TABLE_KINDS:
        table_id = tables.get(version_id, {}).get(_label(span.table_label or ""))
        tokens = value_tokens(span.exact_text)
        if table_id is None or not tokens:
            return None, "table label not found in the parse"
        return (
            AlignedSpan(
                span.span_id, version_id, relevance, counterevidence, table_id=table_id,
                tokens=tokens,
            ),
            "",
        )  # fmt: skip
    if locator is None:
        return None, "parse output not available"
    match = locator.locate(span.exact_text, page_hint=span.page)
    if match is None:
        return None, "exact_text not found in the parse"
    return (
        AlignedSpan(
            span.span_id, version_id, relevance, counterevidence,
            char_start=match.char_start, char_end=match.char_end,
        ),
        "",
    )  # fmt: skip


def _rounded(value: float | None) -> float | None:
    return round(value, 2) if value is not None else None
