"""The retrieval comparison (configurations A to D) on the fixture benchmark.

The fixture is two generated papers and eleven questions: it proves that the harness aligns
gold spans, scores every configuration through the same code path as a user's search, and
records the run. It is not evidence about retrieval quality on real papers.
"""

import json
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import cli
from app.application.evaluation.retrieval import RetrievalEvaluation
from app.composition import RetrievalStack
from app.core.config import Settings
from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.retrieval.records import EvaluationRun
from app.infrastructure.evaluation.questions import load_questions
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from tests.integration.conftest import Lab, TestDatabaseSettings
from tests.integration.test_retrieval import MakeShelf, Shelf, drain, index, indexing, shelf

__all__ = ["drain", "index", "indexing", "shelf"]  # fixtures shared with the retrieval tests

FIXTURE = Path(__file__).resolve().parents[1] / "data" / "retrieval_benchmark"
QUESTIONS = load_questions(FIXTURE)


@pytest.fixture
def evaluation(client: TestClient, app_engine: Engine, object_root: Path) -> RetrievalEvaluation:
    store = FilesystemBlobStore(object_root)
    return RetrievalEvaluation(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant_id: TenantScopedStore(store, tenant_id),
        client.app.state.retrieval,  # type: ignore[attr-defined]
        resamples=200,
    )


def _run(evaluation: RetrievalEvaluation, made: Shelf, **options: Any) -> EvaluationRun:
    return evaluation.run(
        made.lab.tenant_id,
        made.lab.workspace_id,
        UUID(made.project_id),
        QUESTIONS,
        benchmark="fixture",
        **options,
    )


def _scores(outputs: Any) -> dict[str, Any]:
    """Everything a run measured except how long it took."""
    return {
        name: (configuration["metrics"], configuration["slices"], configuration["questions"])
        for name, configuration in outputs["configurations"].items()
    }


def test_every_configuration_is_scored_on_the_same_questions(
    alpha: Lab, shelf: MakeShelf, evaluation: RetrievalEvaluation, owner_engine: Engine
) -> None:
    made = shelf(alpha)

    run = _run(evaluation, made)

    outputs = run.outputs
    assert outputs is not None
    assert run.suite == "retrieval-baselines"
    assert run.status.value == "succeeded"
    assert outputs["questions_scored"] == 10
    assert outputs["gold_spans"] == 14
    assert outputs["excluded_questions"] == [
        {"question_id": "GQ-9011", "reason": "no gold spans (negative answer)"}
    ]
    # Every gold span was placed in the parse that the chunks were cut from.
    assert outputs["alignment"] == {"unaligned_spans": [], "missing_paper_versions": []}
    assert outputs["coverage"]["papers_indexed"] == 2
    assert list(outputs["configurations"]) == ["A", "B", "C", "D"]
    assert [c["mode"] for c in outputs["configurations"].values()] == [
        "keyword", "dense", "hybrid", "hybrid",
    ]  # fmt: skip

    for name, configuration in outputs["configurations"].items():
        assert configuration["use_planner"] is False, name
        # D is C with graph retrieval fused in; nothing else differs.
        assert configuration["use_graph"] is (name == "D"), name
        metrics = configuration["metrics"]
        recall = metrics["recall@10"]
        assert recall["n"] == 10
        assert 0.0 <= recall["ci95_low"] <= recall["mean"] <= recall["ci95_high"] <= 1.0
        # On a corpus this small every baseline finds most of the evidence.
        assert recall["mean"] >= 0.8, name
        assert metrics["recall@1"]["mean"] <= metrics["recall@5"]["mean"] <= recall["mean"]
        assert 0.0 < metrics["mrr"]["mean"] <= 1.0
        assert 0.0 < metrics["ndcg@10"]["mean"] <= 1.0
        # One question has counter-evidence; its recall is reported on its own.
        assert metrics["counterevidence_recall"]["n"] == 1
        assert [row["question_id"] for row in configuration["questions"]] == [
            f"GQ-{number}" for number in range(9001, 9011)
        ]
        slices = configuration["slices"]
        assert set(slices["difficulty_tag"]) >= {"single_paper", "multi_paper", "table_required"}
        assert slices["category"]["paper_lookup"]["recall@10"]["n"] == 4
        # The table question is answered by the table chunk: table spans align and score.
        assert slices["difficulty_tag"]["table_required"]["recall@10"]["mean"] == 1.0, name
        assert configuration["latency_ms"]["p50"] > 0

    assert [(c["baseline"], c["candidate"]) for c in outputs["comparisons"]] == [
        ("A", "B"), ("A", "C"), ("A", "D"), ("B", "C"), ("B", "D"), ("C", "D"),
    ]  # fmt: skip
    difference = outputs["comparisons"][1]["difference"]
    assert set(difference) == {"recall@10", "mrr", "ndcg@10"}
    assert difference["mrr"]["mean"] == pytest.approx(
        outputs["configurations"]["C"]["metrics"]["mrr"]["mean"]
        - outputs["configurations"]["A"]["metrics"]["mrr"]["mean"],
        abs=1e-3,
    )

    # The run is stored with what produced it.
    assert run.inputs["benchmark"] == "fixture"
    assert run.inputs["benchmark_versions"] == ["0.0.1"]
    assert run.inputs["project_id"] == made.project_id
    assert run.versions["embedding"]["model"] == "feature-hashing"
    assert run.configuration["rank_cutoff"] == 10
    with owner_engine.begin() as connection:
        stored = connection.execute(
            text("SELECT suite, status, outputs, tenant_id FROM evaluation_runs WHERE id = :id"),
            {"id": run.id},
        ).one()
    assert (stored.suite, stored.status, stored.tenant_id) == (
        "retrieval-baselines", "succeeded", alpha.tenant_id,
    )  # fmt: skip
    assert stored.outputs == json.loads(json.dumps(outputs))


def test_the_same_index_and_questions_give_the_same_scores(
    alpha: Lab, shelf: MakeShelf, evaluation: RetrievalEvaluation
) -> None:
    made = shelf(alpha)

    first = _run(evaluation, made)
    second = _run(evaluation, made)

    assert first.id != second.id
    assert _scores(first.outputs) == _scores(second.outputs)
    assert first.outputs is not None
    assert second.outputs is not None
    assert first.outputs["comparisons"] == second.outputs["comparisons"]
    assert first.outputs["coverage"] == second.outputs["coverage"]


def test_gold_evidence_that_is_not_in_the_project_is_reported_and_counts_as_missed(
    alpha: Lab, shelf: MakeShelf, evaluation: RetrievalEvaluation
) -> None:
    made = shelf(alpha, select=["worldsim"])

    outputs = _run(evaluation, made).outputs

    assert outputs is not None
    alignment = outputs["alignment"]
    assert alignment["missing_paper_versions"] == ["FIX-DREAMFLOW (fixture v1)"]
    unaligned = {(item["question_id"], item["span_id"]) for item in alignment["unaligned_spans"]}
    assert unaligned == {
        ("GQ-9005", "S1"),
        ("GQ-9006", "S1"),
        ("GQ-9007", "S2"),
        ("GQ-9008", "S2"),
        ("GQ-9009", "S1"),
    }
    rows = {row["question_id"]: row for row in outputs["configurations"]["A"]["questions"]}
    # The question is still scored, and the number goes down instead of the question vanishing.
    assert outputs["questions_scored"] == 10
    assert rows["GQ-9005"]["recall@10"] == 0.0
    assert rows["GQ-9005"]["missed_spans"] == ["S1"]
    assert rows["GQ-9007"]["recall@10"] == 0.5
    assert rows["GQ-9003"]["recall@10"] == 1.0
    assert outputs["configurations"]["A"]["metrics"]["recall@10"]["mean"] <= 0.6


def test_a_run_needs_questions_to_score_and_a_project_to_search(
    alpha: Lab, shelf: MakeShelf, evaluation: RetrievalEvaluation
) -> None:
    made = shelf(alpha, select=[])

    with pytest.raises(InvalidInputError, match="no question with gold spans"):
        _run(evaluation, made, split="test")
    with pytest.raises(InvalidInputError, match="at least one retrieval configuration"):
        _run(evaluation, made, configurations=[])
    with pytest.raises(InvalidInputError, match="unique"):
        evaluation.run(
            alpha.tenant_id, alpha.workspace_id, UUID(made.project_id), [*QUESTIONS, QUESTIONS[0]],
            benchmark="fixture",
        )  # fmt: skip
    with pytest.raises(NotFoundError):
        evaluation.run(alpha.tenant_id, alpha.workspace_id, uuid4(), QUESTIONS, benchmark="fixture")
    # Only the negative question is left out when the dev split is asked for.
    outputs = _run(evaluation, made, split="dev").outputs
    assert outputs is not None
    assert outputs["questions_scored"] == 10
    assert len(outputs["alignment"]["unaligned_spans"]) == 14


# --------------------------------------------------------------------------- commands
@pytest.fixture
def commands(
    client: TestClient,
    test_database: TestDatabaseSettings,
    object_root: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Operator commands against the test database, sharing the API's index as two processes
    share a server."""
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=test_database.app_database_url,
        storage_backend="filesystem",
        storage_path=str(object_root),
    )
    state = client.app.state  # type: ignore[attr-defined]
    stack = RetrievalStack(
        state.search_index, state.indexing, state.retrieval, state.research, None
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "retrieval_stack", lambda *arguments, **keywords: stack)


def _scope(made: Shelf) -> list[str]:
    return ["--tenant-id", str(made.lab.tenant_id), "--workspace-id", str(made.lab.workspace_id)]


def test_the_evaluation_command_prints_a_summary_and_writes_the_report(
    alpha: Lab,
    shelf: MakeShelf,
    commands: None,
    capsys: pytest.CaptureFixture[str],
    tmp_path: Path,
    owner_engine: Engine,
) -> None:
    made = shelf(alpha)
    report = tmp_path / "report.json"

    code = cli.main(
        [
            "evaluate-retrieval", *_scope(made), "--project-id", made.project_id,
            "--questions", str(FIXTURE), "--split", "dev", "--output", str(report),
        ]
    )  # fmt: skip

    assert code == 0
    summary = json.loads(capsys.readouterr().out)
    assert summary["questions_scored"] == 10
    assert set(summary["metrics"]) == {"A", "B", "C", "D"}
    assert summary["metrics"]["C"]["recall@10"]["mean"] >= 0.8
    written = json.loads(report.read_text("utf-8"))
    assert written["evaluation_run_id"] == summary["evaluation_run_id"]
    assert written["inputs"]["benchmark"] == "retrieval_benchmark"
    assert written["outputs"]["configurations"]["A"]["questions"]
    with owner_engine.begin() as connection:
        stored = connection.execute(
            text("SELECT count(*) FROM evaluation_runs WHERE id = :id"),
            {"id": summary["evaluation_run_id"]},
        ).scalar_one()
    assert stored == 1


def test_the_reindex_command_reports_what_it_changed(
    alpha: Lab, shelf: MakeShelf, commands: None, capsys: pytest.CaptureFixture[str]
) -> None:
    made = shelf(alpha)

    assert cli.main(["reindex", *_scope(made)]) == 0
    in_sync = json.loads(capsys.readouterr().out)
    assert in_sync["paper_versions"] == 2
    assert (in_sync["points_written"], in_sync["points_removed"]) == (0, 0)
    assert in_sync["rebuilt"] is False

    assert cli.main(["reindex", *_scope(made), "--rebuild"]) == 0
    rebuilt = json.loads(capsys.readouterr().out)
    assert rebuilt["points_written"] == rebuilt["chunks"] > 0
    assert rebuilt["rebuilt"] is True


def test_commands_fail_with_a_message_instead_of_a_traceback(
    alpha: Lab,
    shelf: MakeShelf,
    commands: None,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    made = shelf(alpha, select=[])

    arguments = ["evaluate-retrieval", *_scope(made), "--project-id", made.project_id]
    assert cli.main([*arguments, "--questions", str(tmp_path)]) == 1
    assert "no question files" in capsys.readouterr().err

    # GraphRAG configurations without a community index would measure something else.
    arguments = [*arguments, "--questions", str(FIXTURE), "--configurations"]
    assert cli.main([*arguments, "C,E"]) == 1
    assert "need a community index" in capsys.readouterr().err
    with pytest.raises(SystemExit) as usage:
        cli.main([*arguments, "C,Z"])
    assert usage.value.code == 2
    assert "unknown: Z" in capsys.readouterr().err

    # An index that lives inside one process is of no use to a separate command.
    in_memory = Settings(_env_file=None, environment="test", vector_backend="memory")
    monkeypatch.setattr(cli, "get_settings", lambda: in_memory)
    assert cli.main(["reindex", *_scope(made)]) == 1
    assert "RESEARCH_VECTOR_BACKEND" in capsys.readouterr().err
