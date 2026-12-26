"""Workflow B end to end: the search index follows ingestion, and questions are answered from it.

The exit gate of retrieval and baseline question answering:
* the index is a projection: built through the outbox, idempotent, and rebuilt to the same state;
* search stays inside the caller's tenant, workspace and project, whatever the index holds;
* an answer consists of statements whose citations resolve to their place in the paper, and
  everything that could not be established is kept apart with the reason.

Everything runs in-process: the test database, an in-memory index, the hashing embedding and the
quoting synthesizer. No model is called.
"""

from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.application.ports import SupportVerifier, Synthesizer
from app.application.research.service import ResearchService, ResearchSettings
from app.application.retrieval.indexing import IndexingService
from app.domain.ai.budget import TokenBudget
from app.domain.common.errors import InvariantViolationError
from app.domain.extraction.contracts import SupportQuestion, SupportVerdict, VerifierIdentity
from app.domain.ingestion.models import IngestionFailure
from app.domain.research.models import (
    Draft,
    DraftCitation,
    DraftStatement,
    Passage,
    SynthesizerIdentity,
)
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import (
    IndexFilter,
    IndexPoint,
    IndexQuery,
    IndexScope,
    RetrievalMode,
)
from app.domain.vocabulary import ChunkType, FailureClass
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.retrieval.embedding import HashingEmbedder
from app.infrastructure.retrieval.qdrant import QdrantChunkIndex
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import Worker, graph_handlers
from tests.integration.conftest import Lab, as_tenant
from tests.support.pdf import sample_paper, second_paper

WORLDSIM_FVD = "WorldSim achieves an FVD of 94.1 on Kinetics-600"
FVD_QUESTION = "What FVD does WorldSim reach on Kinetics-600?"


# -------------------------------------------------------------------------- fixtures
@pytest.fixture
def indexing(client: TestClient) -> IndexingService:
    return client.app.state.indexing  # type: ignore[no-any-return, attr-defined]


@pytest.fixture
def index(client: TestClient) -> QdrantChunkIndex:
    return client.app.state.search_index  # type: ignore[no-any-return, attr-defined]


def run_worker(client: TestClient, app_engine: Engine, object_root: Path) -> None:
    """Run a worker until no work is left. Its index, graph and community index are the API's,
    as with a shared server, and it delivers events to them as the production worker does."""
    state = client.app.state  # type: ignore[attr-defined]
    store = FilesystemBlobStore(object_root)
    pipeline = IngestionPipeline(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        PdfLayoutParser(),
        BuiltinExtractor(),
        None,
        PipelineSettings(indexing_poll_seconds=0),
    )
    Worker(
        PostgresWorkQueue(app_engine), pipeline, worker_id="test-worker",
        lease_seconds=300, poll_seconds=0.01,
        handlers=graph_handlers(
            state.indexing.handle_ingested, state.graph_projector, state.graphrag_indexer
        ),
    ).run(drain=True)  # fmt: skip


@pytest.fixture
def drain(client: TestClient, app_engine: Engine, object_root: Path) -> Callable[[], None]:
    return lambda: run_worker(client, app_engine, object_root)


@dataclass(frozen=True)
class Shelf:
    """A project with ingested papers."""

    lab: Lab
    project_id: str
    uploads: dict[str, dict[str, Any]]

    @property
    def base(self) -> str:
        return f"{self.lab.base}/projects/{self.project_id}"

    def paper_id(self, name: str) -> str:
        return str(self.uploads[name]["paper_id"])

    def version_id(self, name: str) -> str:
        return str(self.uploads[name]["version"]["id"])

    def search(self, query: str, expected: int = 200, **body: Any) -> Any:
        return self.lab.viewer.post(f"{self.base}/search", {"query": query, **body}, expected)

    def ask(self, question: str, expected: int = 201, **body: Any) -> Any:
        return self.lab.researcher.post(
            f"{self.base}/research-runs", {"question": question, **body}, expected
        )


type MakeShelf = Callable[..., Shelf]


def stock(
    lab: Lab, files: Mapping[str, bytes], select: Sequence[str], drain: Callable[[], None]
) -> Shelf:
    """Upload and ingest papers, then make a project of the ``select``ed ones."""
    uploads = {
        name: lab.researcher.upload(f"{lab.base}/uploads", data) for name, data in files.items()
    }
    drain()
    for upload in uploads.values():
        job = lab.viewer.get(f"{lab.base}/ingestion-jobs/{upload['job']['id']}")
        assert job["state"] == "COMPLETED", job
    project = lab.researcher.post(f"{lab.base}/projects", {"name": "World models"})
    for name in select:
        if name in uploads:
            lab.researcher.put(
                f"{lab.base}/projects/{project['id']}/papers/{uploads[name]['paper_id']}"
            )
    return Shelf(lab, project["id"], uploads)


@pytest.fixture
def shelf(drain: Callable[[], None]) -> MakeShelf:
    def make(lab: Lab, select: Sequence[str] = ("worldsim", "dreamflow"), **papers: bytes) -> Shelf:
        files = papers or {"worldsim": sample_paper(), "dreamflow": second_paper()}
        return stock(lab, files, list(papers) if papers else select, drain)

    return make


def _status(lab: Lab) -> dict[str, Any]:
    return lab.viewer.get(f"{lab.base}/search-index")  # type: ignore[no-any-return]


def _count(engine: Engine, lab: Lab, table: str) -> int:
    with engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        return int(connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one())  # noqa: S608


def _flat(value: str) -> str:
    return " ".join(value.split())


# ------------------------------------------------------------------------ stand-ins
class Scripted:
    """A synthesizer that returns what a test tells it to, given the retrieved passages."""

    def __init__(self, write: Callable[[Sequence[Passage]], Draft]) -> None:
        self._write = write

    @property
    def identity(self) -> SynthesizerIdentity:
        return SynthesizerIdentity("test", "scripted", "none", "1")

    def synthesize(
        self,
        question: str,
        passages: Sequence[Passage],
        *,
        max_statements: int,
        budget: TokenBudget,
    ) -> Draft:
        return self._write(passages)


class Judge:
    """V3 stand-in with a fixed verdict."""

    def __init__(self, supported: bool) -> None:
        self._supported = supported

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity("test:judge", "1")

    def check(
        self, questions: Sequence[SupportQuestion], *, budget: TokenBudget
    ) -> list[SupportVerdict]:
        verdict = "supported" if self._supported else "not_supported"
        return [SupportVerdict(q.key, verdict, "stand-in") for q in questions]  # type: ignore[arg-type]


type UseSynthesizer = Callable[..., None]


@pytest.fixture
def use(client: TestClient, app_engine: Engine, object_root: Path) -> Iterator[UseSynthesizer]:
    """Answer with another synthesizer for the rest of the test."""
    state = client.app.state  # type: ignore[attr-defined]
    original = state.research

    def install(
        synthesizer: Synthesizer,
        verifier: SupportVerifier | None = None,
        settings: ResearchSettings | None = None,
    ) -> None:
        store = FilesystemBlobStore(object_root)
        state.research = ResearchService(
            PostgresUnitOfWorkFactory(app_engine),
            lambda tenant_id: TenantScopedStore(store, tenant_id),
            state.retrieval,
            synthesizer,
            verifier,
            settings=settings,
        )

    yield install
    state.research = original


def _key(passages: Sequence[Passage], needle: str) -> str:
    return next(p.key for p in passages if needle in _flat(p.chunk.text))


def _point(chunk_id: UUID, made: Shelf, name: str, content: str) -> IndexPoint:
    """A point written by something other than the indexing service."""
    return IndexPoint(
        chunk_id=chunk_id,
        paper_id=UUID(made.paper_id(name)),
        paper_version_id=UUID(made.version_id(name)),
        parse_run_id=uuid4(),
        chunk_type=ChunkType.TEXT,
        section_kind=None,
        page_start=1,
        page_end=1,
        content_hash="0" * 64,
        chunker_version="planted",
        projection_version=1,
        dense=HashingEmbedder().embed_query(content),
        sparse=Bm25Encoder().document(content),
    )


# -------------------------------------------------------------------------- indexing
def test_an_ingested_paper_is_indexed_through_the_outbox(
    alpha: Lab, shelf: MakeShelf, owner_engine: Engine
) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    status = _status(alpha)
    assert status["in_sync"] is True
    assert status["chunks"] == status["points"] > 0
    assert (status["projection_version"], status["projection_status"]) == (1, "current")

    with owner_engine.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT chunk_type, section_kind, heading_text, char_start, char_end, table_id, "
                "text, paper_version_id FROM document_chunks WHERE tenant_id = :t ORDER BY ordinal"
            ),
            {"t": alpha.tenant_id},
        ).all()
    assert {str(row.paper_version_id) for row in rows} == {made.version_id("worldsim")}
    kinds = [row.chunk_type for row in rows]
    assert kinds.count("table") == 1
    assert kinds.count("text") >= 6
    # The reference list is not evidence and is not indexed; a heading is metadata.
    assert "references" not in {row.section_kind for row in rows}
    assert not any("Video prediction with transformers" in row.text for row in rows)
    limitations = next(row for row in rows if row.heading_text == "Limitations")
    assert limitations.text.startswith("Our model fails on rollouts longer than 64 frames")
    table = next(row for row in rows if row.chunk_type == "table")
    assert table.table_id is not None
    assert table.char_start is None
    assert table.text.splitlines() == [
        "Table 1: Video prediction on Kinetics-600.",
        "Baseline | FVD: 120.5 | PSNR: 24.1",
        "WorldSim | FVD: 94.1 | PSNR: 26.3",
    ]


def test_indexing_again_writes_nothing_and_a_rebuild_gives_the_same_index(
    alpha: Lab, shelf: MakeShelf, indexing: IndexingService, index: QdrantChunkIndex
) -> None:
    made = shelf(alpha)
    scope = IndexScope(alpha.tenant_id, alpha.workspace_id)
    before = index.chunk_ids(scope)
    chunks = _status(alpha)["chunks"]

    report = indexing.index_version(
        alpha.tenant_id, alpha.workspace_id, UUID(made.version_id("worldsim"))
    )
    assert report is not None
    assert report.points_written == 0
    assert report.points_removed == 0
    assert index.chunk_ids(scope) == before

    rebuilt = indexing.reconcile(alpha.tenant_id, alpha.workspace_id, rebuild=True)
    assert rebuilt["paper_versions"] == 2
    assert rebuilt["points_written"] == len(before) == rebuilt["chunks"]
    assert rebuilt["points_removed"] == 0
    assert index.chunk_ids(scope) == before
    status = _status(alpha)
    assert status["chunks"] == chunks
    assert status["projection_version"] == 2
    assert status["in_sync"] is True


def test_reconcile_restores_a_lost_point_and_removes_one_without_a_chunk(
    alpha: Lab, shelf: MakeShelf, indexing: IndexingService, index: QdrantChunkIndex
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    scope = IndexScope(alpha.tenant_id, alpha.workspace_id)
    expected = index.chunk_ids(scope)

    lost = sorted(expected, key=str)[0]
    index.delete(scope, [lost])
    index.upsert(scope, [_point(uuid4(), made, "worldsim", "left over from a deleted parse")])
    status = _status(alpha)
    assert (status["missing_points"], status["orphan_points"]) == (1, 1)
    assert status["in_sync"] is False

    result = indexing.reconcile(alpha.tenant_id, alpha.workspace_id)

    assert (result["points_written"], result["points_removed"]) == (1, 1)
    assert index.chunk_ids(scope) == expected
    assert _status(alpha)["in_sync"] is True


# ---------------------------------------------------------------------------- search
@pytest.mark.parametrize("mode", ["keyword", "dense", "hybrid"])
def test_every_baseline_finds_the_passage_that_answers(
    alpha: Lab, shelf: MakeShelf, mode: str
) -> None:
    made = shelf(alpha)

    found = made.search(FVD_QUESTION, mode=mode, top_k=5)

    assert found["mode"] == mode
    hits = found["hits"]
    assert [hit["rank"] for hit in hits] == list(range(1, len(hits) + 1))
    assert any(WORLDSIM_FVD in _flat(hit["text"]) for hit in hits[:4]), hits
    # The question names one paper, so the plan searches only that one.
    assert found["plan"]["intent"] == "single_paper"
    assert found["plan"]["mentioned_papers"] == [made.paper_id("worldsim")]
    for hit in hits:
        assert hit["paper_id"] == made.paper_id("worldsim")
        assert hit["paper_version_id"] == made.version_id("worldsim")
        assert hit["paper_title"] == "WorldSim: Latent Video World Models"
        assert 1 <= hit["page_start"] <= hit["page_end"] <= 2
        if hit["chunk_type"] == "table":
            assert hit["table_id"] is not None
        else:
            assert hit["char_end"] - hit["char_start"] == len(hit["text"])
    assert found["coverage"]["papers_in_scope"] == 2
    assert found["coverage"]["papers_indexed"] == 2


def test_keyword_search_ranks_the_exact_wording_first(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha)

    found = made.search("How slow is inference per rollout?", mode="keyword")

    top = found["hits"][0]
    assert "taking 12 seconds per rollout" in _flat(top["text"])
    assert top["section"] == "Limitations"
    assert top["section_kind"] == "limitations"
    assert top["paper_id"] == made.paper_id("dreamflow")
    assert top["page_start"] == 2


def test_the_plan_follows_the_question(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha)

    quoted = made.search('Which paper says "classifier-free guidance"?')
    assert quoted["mode"] == "keyword"
    assert "classifier-free guidance" in _flat(quoted["hits"][0]["text"])

    both = made.search("How do WorldSim and DreamFlow differ in FVD?")
    plan = both["plan"]
    assert plan["intent"] == "comparison"
    assert set(plan["mentioned_papers"]) == {made.paper_id("worldsim"), made.paper_id("dreamflow")}
    # One search per named paper and one over both: each paper contributes its best passages.
    assert len(plan["queries"]) == 3
    assert {hit["paper_id"] for hit in both["hits"]} == set(plan["mentioned_papers"])

    forced = made.search('Which paper says "classifier-free guidance"?', mode="dense")
    assert forced["mode"] == "dense"


def test_search_never_leaves_the_project(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha, select=["worldsim"])

    found = made.search("slow inference daytime scenes diffusion driving", top_k=50)

    assert found["coverage"]["papers_in_scope"] == 1
    assert {hit["paper_id"] for hit in found["hits"]} <= {made.paper_id("worldsim")}
    assert not any("DreamFlow" in hit["text"] for hit in found["hits"])

    # A paper of the library that is not in the project cannot be asked for either.
    refused = made.search("inference", 422, paper_ids=[made.paper_id("dreamflow")])
    assert refused["code"] == "invalid_input"
    narrowed = made.search("latent dynamics", paper_ids=[made.paper_id("worldsim")])
    assert narrowed["hits"]


def test_an_empty_project_has_nothing_to_search(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha, select=[])

    found = made.search(FVD_QUESTION)
    assert found["hits"] == []
    assert found["coverage"]["papers_in_scope"] == 0

    answer = made.ask(FVD_QUESTION)["answer"]
    assert answer["status"] == "insufficient_evidence"
    assert answer["statements"] == []
    assert answer["note"] == "nothing was retrieved from the papers in scope"


def test_requests_are_validated(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    made.search("   ", 422)
    made.search("x" * 2001, 422)
    made.search(FVD_QUESTION, 422, top_k=0)
    made.search(FVD_QUESTION, 422, mode="semantic")
    made.search(FVD_QUESTION, 422, unknown_field=True)
    missing = alpha.viewer.post(
        f"{alpha.base}/projects/{uuid4()}/search", {"query": FVD_QUESTION}, 404
    )
    assert missing["code"] == "not_found"


def test_a_search_is_recorded_and_the_record_cannot_be_changed(
    alpha: Lab, shelf: MakeShelf, owner_engine: Engine
) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    found = made.search(FVD_QUESTION, mode="hybrid")

    with owner_engine.begin() as connection:
        run = connection.execute(
            text("SELECT status, inputs, outputs, versions FROM retrieval_runs WHERE id = :id"),
            {"id": found["retrieval_run_id"]},
        ).one()
    assert run.status == "succeeded"
    assert run.inputs["query"] == FVD_QUESTION
    assert [hit["chunk_id"] for hit in run.outputs["hits"]] == [
        hit["chunk_id"] for hit in found["hits"]
    ]
    assert run.versions["embedding"]["model"] == "feature-hashing"
    assert run.versions["fusion"] == "rrf-60"
    assert run.versions["collection"] == _status(alpha)["collection"]

    for statement in (
        "UPDATE retrieval_runs SET outputs = '{}' WHERE id = :id",
        "DELETE FROM retrieval_runs WHERE id = :id",
    ):
        with pytest.raises(DBAPIError), owner_engine.begin() as connection:
            connection.execute(text(statement), {"id": found["retrieval_run_id"]})


# ------------------------------------------------------------------ tenant isolation
def test_search_and_answers_stay_inside_the_tenant(
    alpha: Lab, beta: Lab, shelf: MakeShelf, index: QdrantChunkIndex
) -> None:
    ours = shelf(alpha)
    theirs = shelf(beta, secret=sample_paper(marker="Tokamak plasma zebra."))

    # Both tenants' points are in one collection; each sees its own.
    assert "Tokamak" in _flat(theirs.search("tokamak plasma zebra")["hits"][0]["text"])
    found = ours.search("tokamak plasma zebra", top_k=50)
    assert not any("Tokamak" in hit["text"] for hit in found["hits"])
    answer = ours.ask("What does the paper say about tokamak plasma zebra?")["answer"]
    assert "Tokamak" not in str(answer)

    # Another tenant's workspace, project and runs do not exist for the caller.
    run = ours.ask(FVD_QUESTION)
    for path in (
        f"{ours.base}/research-runs/{run['id']}",
        f"{ours.base}/research-runs",
        f"{alpha.base}/search-index",
    ):
        assert beta.admin.request("GET", path).status_code == 404
    assert beta.admin.request("POST", f"{ours.base}/search", {"query": "FVD"}).status_code == 404
    asked = beta.admin.request("POST", f"{ours.base}/research-runs", {"question": FVD_QUESTION})
    assert asked.status_code == 404
    # The caller's own workspace with another tenant's project is no way in either.
    crossed = beta.admin.request(
        "POST", f"{beta.base}/projects/{ours.project_id}/search", {"query": "FVD"}
    )
    assert crossed.status_code == 404

    # At the index itself: a scope is both identifiers, and a mixed one matches nothing.
    query = IndexQuery(
        mode=RetrievalMode.KEYWORD, limit=50, sparse=Bm25Encoder().query("WorldSim FVD Kinetics")
    )
    own = IndexScope(alpha.tenant_id, alpha.workspace_id)
    assert index.search(own, query)
    assert index.search(IndexScope(beta.tenant_id, alpha.workspace_id), query) == []
    assert index.search(IndexScope(alpha.tenant_id, beta.workspace_id), query) == []
    assert index.chunk_ids(IndexScope(beta.tenant_id, alpha.workspace_id)) == set()
    # Deleting by identifier from another scope removes nothing.
    points = index.chunk_ids(own)
    index.delete(IndexScope(beta.tenant_id, beta.workspace_id), points)
    assert index.chunk_ids(own) == points


def test_a_point_that_names_a_foreign_chunk_shows_nothing(
    alpha: Lab, beta: Lab, shelf: MakeShelf, index: QdrantChunkIndex, owner_engine: Engine
) -> None:
    """Defence in depth: text is read from PostgreSQL under row-level security, so even a
    wrong point in the caller's own scope cannot show another tenant's text."""
    ours = shelf(alpha, worldsim=sample_paper())
    shelf(beta, secret=sample_paper(marker="Tokamak plasma zebra."))
    with owner_engine.begin() as connection:
        foreign = connection.execute(
            text("SELECT id FROM document_chunks WHERE tenant_id = :t AND text LIKE '%Tokamak%'"),
            {"t": beta.tenant_id},
        ).scalar_one()
    scope = IndexScope(alpha.tenant_id, alpha.workspace_id)
    wrong = _point(foreign, ours, "worldsim", "Tokamak plasma zebra.")
    # The index refuses to replace the entry of the other tenant, so the wrong one can only be
    # planted once that entry is gone.
    with pytest.raises(InvariantViolationError, match="another workspace"):
        index.upsert(scope, [wrong])
    index.delete(IndexScope(beta.tenant_id, beta.workspace_id), [foreign])
    index.upsert(scope, [wrong])
    query = IndexQuery(
        mode=RetrievalMode.KEYWORD,
        limit=5,
        sparse=Bm25Encoder().query("tokamak plasma zebra"),
        where=IndexFilter(paper_ids=frozenset({UUID(ours.paper_id("worldsim"))})),
    )
    assert index.search(scope, query)[0].chunk_id == foreign  # the index does return it

    found = ours.search("tokamak plasma zebra", mode="keyword", top_k=50)

    assert str(foreign) not in {hit["chunk_id"] for hit in found["hits"]}
    assert not any("Tokamak" in hit["text"] for hit in found["hits"])
    index.delete(scope, [foreign])


# --------------------------------------------------------------------------- answers
def test_an_answer_cites_spans_that_resolve_in_the_paper(
    alpha: Lab, shelf: MakeShelf, owner_engine: Engine
) -> None:
    made = shelf(alpha)

    run = made.ask(FVD_QUESTION)

    assert run["status"] == "succeeded"
    assert run["question"] == FVD_QUESTION
    assert run["finished_at"] is not None
    assert run["versions"]["synthesizer"]["model"] == "extractive"
    answer = run["answer"]
    assert answer["status"] == "answered"
    assert answer["unsupported"] == []
    texts = [statement["text"] for statement in answer["statements"]]
    assert "WorldSim reaches an FVD of 94.1 on Kinetics-600." in texts
    assert "WorldSim | FVD: 94.1 | PSNR: 26.3" in texts
    assert all(statement["citations"] for statement in answer["statements"])
    numbers = [citation["number"] for citation in answer["citations"]]
    assert numbers == list(range(1, len(numbers) + 1))
    assert f"{texts[0]} [1]" in answer["text"]

    for citation in answer["citations"]:
        assert citation["paper_id"] == made.paper_id("worldsim")
        assert citation["paper_version_id"] == made.version_id("worldsim")
        assert citation["retraction_status"] == "none"
        assert citation["verification_status"] == "locator_verified"
        assert [rule["rule"] for rule in citation["layers"]["locator"]] == ["R1", "R2", "R3", "R4"]
        # The stored span resolves again, independently of the run that created it.
        resolution = alpha.viewer.get(f"{alpha.base}/spans/{citation['span_id']}/resolution")
        assert resolution["resolved"] is True, resolution
        assert resolution["span"]["exact_text"] == citation["exact_text"]
        assert resolution["span"]["paper_version_id"] == citation["paper_version_id"]

    by_text = {statement["text"]: statement for statement in answer["statements"]}
    row = by_text["WorldSim | FVD: 94.1 | PSNR: 26.3"]
    assert row["basis"] == "table_row"
    cited = next(c for c in answer["citations"] if c["number"] == row["citations"][0])
    assert cited["span_kind"] == "table_region"
    assert cited["display_text"] == "WorldSim | FVD: 94.1 | PSNR: 26.3"
    assert cited["exact_text"] == "Method FVD PSNR WorldSim 94.1 26.3"
    sentence = by_text["WorldSim reaches an FVD of 94.1 on Kinetics-600."]
    assert sentence["basis"] == "verbatim"
    cited = next(c for c in answer["citations"] if c["number"] == sentence["citations"][0])
    assert (cited["span_kind"], cited["section"], cited["page_start"]) == ("text", "Abstract", 1)

    coverage = answer["coverage"]
    assert coverage["papers_in_scope"] == 2
    assert coverage["retrieval_mode"] == "hybrid"
    assert coverage["queries"] == [FVD_QUESTION]
    assert len(coverage["limitations"]) == 3
    assert answer["usage"] == {"input_tokens": 0, "output_tokens": 0, "cost_estimate_usd": None}

    # The evidence bundle is stored row by row, next to the answer.
    with owner_engine.begin() as connection:
        rows = connection.execute(
            text(
                "SELECT statement_ordinal, ordinal, evidence_span_id, verification_status "
                "FROM research_run_citations WHERE research_run_id = :id "
                "ORDER BY statement_ordinal, ordinal"
            ),
            {"id": run["id"]},
        ).all()
    assert [row.statement_ordinal for row in rows] == list(range(len(answer["statements"])))
    assert {str(row.evidence_span_id) for row in rows} == {
        citation["span_id"] for citation in answer["citations"]
    }
    assert {row.verification_status for row in rows} == {"locator_verified"}


def test_a_question_about_two_papers_is_answered_from_both(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha)

    answer = made.ask("What are the limitations of WorldSim and DreamFlow?")["answer"]

    assert answer["status"] == "answered"
    assert {citation["paper_id"] for citation in answer["citations"]} == {
        made.paper_id("worldsim"),
        made.paper_id("dreamflow"),
    }
    assert {citation["section"] for citation in answer["citations"]} == {"Limitations"}
    texts = " ".join(statement["text"] for statement in answer["statements"])
    assert "fails on rollouts longer than 64 frames" in texts
    assert "taking 12 seconds per rollout" in texts


def test_asking_again_reuses_the_spans_and_stores_a_new_run(
    alpha: Lab, shelf: MakeShelf, app_engine: Engine
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    first = made.ask(FVD_QUESTION)
    spans = _count(app_engine, alpha, "source_spans")

    second = made.ask(FVD_QUESTION)

    assert second["id"] != first["id"]
    assert _count(app_engine, alpha, "source_spans") == spans
    assert [c["span_id"] for c in second["answer"]["citations"]] == [
        c["span_id"] for c in first["answer"]["citations"]
    ]
    assert second["answer"]["text"] == first["answer"]["text"]
    assert (
        second["answer"]["coverage"]["corpus_snapshot_id"]
        == first["answer"]["coverage"]["corpus_snapshot_id"]
    )

    # Stored runs are returned as they were given, newest first.
    assert alpha.viewer.get(f"{made.base}/research-runs/{first['id']}") == first
    listed = alpha.viewer.get(f"{made.base}/research-runs")["items"]
    assert [run["id"] for run in listed] == [second["id"], first["id"]]
    assert alpha.viewer.get(f"{made.base}/research-runs?limit=1")["items"] == [second]
    alpha.viewer.get(f"{made.base}/research-runs/{uuid4()}", 404)


def test_a_question_the_papers_do_not_answer_gets_no_answer(alpha: Lab, shelf: MakeShelf) -> None:
    made = shelf(alpha)

    run = made.ask("Which learning rate schedule was used for protein folding?")

    assert run["status"] == "succeeded"
    answer = run["answer"]
    assert answer["status"] == "insufficient_evidence"
    assert answer["statements"] == []
    assert answer["citations"] == []
    assert answer["text"] == ""
    assert answer["note"]
    # Rule C6: what was searched is part of the answer.
    assert answer["coverage"]["papers_in_scope"] == 2
    assert answer["coverage"]["passages_considered"] > 0


def _mixed_draft(passages: Sequence[Passage]) -> Draft:
    experiments = _key(passages, WORLDSIM_FVD)
    return Draft(
        (
            # Says what its quotation says, in other words: needs the support check.
            DraftStatement(
                "WorldSim scores an FVD of 94.1 on Kinetics-600.",
                (DraftCitation(experiments, WORLDSIM_FVD),),
            ),
            # A quotation that is nowhere in the paper.
            DraftStatement(
                "WorldSim solves video prediction.",
                (
                    DraftCitation(
                        experiments, "WorldSim solves video prediction for every dataset."
                    ),
                ),
            ),
            # A real quotation, and a number it does not contain.
            DraftStatement(
                "WorldSim achieves an FVD of 49.1 on Kinetics-600.",
                (DraftCitation(experiments, WORLDSIM_FVD),),
            ),
            # A passage that was never retrieved.
            DraftStatement("WorldSim is fast.", (DraftCitation("E99", WORLDSIM_FVD),)),
            # A sentence of the paper, attributed to a passage it is not in.
            DraftStatement(
                "WorldSim fails on long rollouts.",
                (DraftCitation(experiments, "Our model fails on rollouts longer than 64 frames"),),
            ),
            # No citation at all.
            DraftStatement("World models are the future.", ()),
        )
    )


def test_statements_that_cannot_be_established_are_kept_out_of_the_answer(
    alpha: Lab, shelf: MakeShelf, use: UseSynthesizer
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    use(Scripted(_mixed_draft), settings=ResearchSettings(max_statements=10))

    answer = made.ask(FVD_QUESTION)["answer"]

    # Nothing is verbatim and nobody checked support: no statement may be shown as supported.
    assert answer["status"] == "insufficient_evidence"
    assert answer["statements"] == []
    assert answer["citations"] == []
    reasons = {item["text"]: item for item in answer["unsupported"]}
    assert reasons["WorldSim scores an FVD of 94.1 on Kinetics-600."]["reasons"] == [
        "support_not_checked"
    ]
    made_up = reasons["WorldSim solves video prediction."]
    assert made_up["reasons"] == ["no_valid_citation"]
    assert made_up["problems"][0]["reason"] == "quote_not_in_passage"
    wrong_number = reasons["WorldSim achieves an FVD of 49.1 on Kinetics-600."]
    assert wrong_number["reasons"] == ["number_not_in_evidence"]
    assert wrong_number["numeric"]["missing"] == ["49.1"]
    assert reasons["WorldSim is fast."]["problems"] == [
        {"passage": "E99", "reason": "unknown_passage"}
    ]
    assert reasons["WorldSim fails on long rollouts."]["problems"][0]["reason"] == (
        "quote_not_in_passage"
    )
    assert reasons["World models are the future."]["reasons"] == ["no_valid_citation"]


def test_a_paraphrase_is_supported_only_when_the_support_check_says_so(
    alpha: Lab, shelf: MakeShelf, use: UseSynthesizer
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    settings = ResearchSettings(max_statements=10)

    use(Scripted(_mixed_draft), Judge(True), settings)
    run = made.ask(FVD_QUESTION)
    answer = run["answer"]
    assert answer["status"] == "answered"
    [statement] = answer["statements"]
    assert statement["text"] == "WorldSim scores an FVD of 94.1 on Kinetics-600."
    assert statement["basis"] == "support_check"
    [citation] = answer["citations"]
    assert citation["verification_status"] == "support_verified"
    assert citation["layers"]["V3"]["outcome"] == "passed"
    assert citation["layers"]["V3"]["verifier"] == "test:judge"
    assert _flat(citation["exact_text"]) == WORLDSIM_FVD
    # The check cannot rescue what the deterministic layers refused.
    assert len(answer["unsupported"]) == 5
    assert run["versions"]["support_verifier"] == {"id": "test:judge", "version": "1"}

    use(Scripted(_mixed_draft), Judge(False), settings)
    answer = made.ask(FVD_QUESTION)["answer"]
    assert answer["statements"] == []
    refused = next(item for item in answer["unsupported"] if "scores" in item["text"])
    assert refused["reasons"] == ["not_supported"]
    assert refused["support"]["outcome"] == "failed"


def test_a_partial_answer_says_so(alpha: Lab, shelf: MakeShelf, use: UseSynthesizer) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    def write(passages: Sequence[Passage]) -> Draft:
        key = _key(passages, WORLDSIM_FVD)
        return Draft(
            (DraftStatement(WORLDSIM_FVD, (DraftCitation(key, WORLDSIM_FVD),)),),
            insufficient=True,
            note="The papers do not report the FVD on other datasets.",
            input_tokens=1200,
            output_tokens=80,
        )

    use(Scripted(write))
    answer = made.ask("What FVD does WorldSim reach on Kinetics-600 and on UCF-101?")["answer"]

    assert answer["status"] == "partially_answered"
    assert answer["note"] == "The papers do not report the FVD on other datasets."
    assert [statement["basis"] for statement in answer["statements"]] == ["verbatim"]
    assert answer["usage"]["input_tokens"] == 1200


def test_a_failed_provider_leaves_a_failed_run(
    alpha: Lab, shelf: MakeShelf, use: UseSynthesizer
) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    def overloaded(passages: Sequence[Passage]) -> Draft:
        raise IngestionFailure(FailureClass.PROVIDER_ERROR, "the provider is overloaded")

    use(Scripted(overloaded))
    run = made.ask(FVD_QUESTION)

    assert run["status"] == "failed"
    assert run["answer"] is None
    assert run["error"] == {
        "failure_class": "provider_error",
        "message": "the provider is overloaded",
    }
    assert alpha.viewer.get(f"{made.base}/research-runs/{run['id']}") == run


def test_work_over_the_token_budget_is_refused_before_a_model_is_called(
    alpha: Lab, shelf: MakeShelf, use: UseSynthesizer
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    calls: list[int] = []

    def write(passages: Sequence[Passage]) -> Draft:
        calls.append(len(passages))
        return Draft(())

    use(Scripted(write), settings=ResearchSettings(token_budget=100, max_output_tokens=50))
    run = made.ask(FVD_QUESTION)

    assert run["status"] == "failed"
    assert run["error"]["failure_class"] == "budget_exceeded"
    assert calls == []


def test_finished_runs_and_their_citations_cannot_be_changed(
    alpha: Lab, shelf: MakeShelf, owner_engine: Engine
) -> None:
    made = shelf(alpha, worldsim=sample_paper())
    run = made.ask(FVD_QUESTION)

    for statement in (
        "UPDATE research_runs SET outputs = '{}' WHERE id = :id",
        "UPDATE research_runs SET status = 'running' WHERE id = :id",
        "DELETE FROM research_runs WHERE id = :id",
        "UPDATE research_run_citations SET ordinal = 9 WHERE research_run_id = :id",
        "DELETE FROM research_run_citations WHERE research_run_id = :id",
    ):
        with pytest.raises(DBAPIError), owner_engine.begin() as connection:
            connection.execute(text(statement), {"id": run["id"]})


def test_a_viewer_can_ask_and_the_audit_trail_records_it(
    alpha: Lab, shelf: MakeShelf, owner_engine: Engine
) -> None:
    made = shelf(alpha, worldsim=sample_paper())

    run = alpha.viewer.post(f"{made.base}/research-runs", {"question": FVD_QUESTION})

    with owner_engine.begin() as connection:
        entry = connection.execute(
            text(
                "SELECT action, after_summary FROM audit_events WHERE object_id = :id "
                "AND object_type = 'research_run'"
            ),
            {"id": run["id"]},
        ).one()
    assert entry.action == "research_run.completed"
    assert entry.after_summary["status"] == "answered"
    assert entry.after_summary["citations"] == len(run["answer"]["citations"])
