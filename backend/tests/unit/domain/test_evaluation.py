"""Retrieval metrics and gold question files (Metric Definitions §6, Benchmark Spec §2.3)."""

import hashlib
import json
import math
from pathlib import Path
from typing import Any
from uuid import uuid4

import jsonschema
import pytest
from pydantic import ValidationError

from app.domain.common.errors import InvalidInputError
from app.domain.evaluation.questions import GoldQuestion
from app.domain.evaluation.retrieval_metrics import (
    AlignedSpan,
    RankedChunk,
    bootstrap_mean,
    covered,
    hits,
    paired_difference,
    percentile,
    score_question,
    summarize,
    value_tokens,
)
from app.infrastructure.evaluation.questions import load_questions
from tests.support.pdf import citing_papers, sample_paper, second_paper, themed_papers

FIXTURE = Path(__file__).resolve().parents[2] / "data" / "retrieval_benchmark"
GRAPH_FIXTURE = Path(__file__).resolve().parents[2] / "data" / "graph_benchmark"
GRAPHRAG_FIXTURE = Path(__file__).resolve().parents[2] / "data" / "graphrag_benchmark"
SCHEMA = Path(__file__).resolve().parents[4] / "evaluations/golden_questions/question.schema.json"

PAPER = uuid4()
OTHER = uuid4()
TABLE = uuid4()


def text_span(span_id: str, start: int, end: int, relevance: int = 2, **more: Any) -> AlignedSpan:
    return AlignedSpan(span_id, PAPER, relevance, char_start=start, char_end=end, **more)


def text_chunk(start: int, end: int, paper: Any = PAPER) -> RankedChunk:
    return RankedChunk(paper, char_start=start, char_end=end)


FILLER = [text_chunk(5000 + n * 100, 5100 + n * 100) for n in range(12)]


# ------------------------------------------------------------------------- span hits
def test_a_chunk_hits_a_span_when_it_holds_half_of_it_in_the_same_paper_version() -> None:
    span = text_span("S1", 100, 200)

    assert len(covered(text_chunk(0, 150), span)) == 50
    assert hits([text_chunk(0, 150)], [span], 10) == {"S1": (1,)}
    assert hits([text_chunk(0, 149)], [span], 10) == {}
    assert hits([text_chunk(150, 900)], [span], 10) == {"S1": (1,)}
    # The same offsets in another paper version are another text.
    assert hits([text_chunk(0, 900, OTHER)], [span], 10) == {}
    # A table chunk has no offsets and cannot hold running text.
    assert hits([RankedChunk(PAPER, table_id=TABLE, text="100 200")], [span], 10) == {}


def test_a_span_split_over_two_chunks_is_hit_when_both_are_in_the_top_k() -> None:
    span = text_span("S1", 100, 200)
    left, right = text_chunk(0, 130), text_chunk(170, 300)

    assert hits([left, *FILLER[:3], right], [span], 5) == {"S1": (1, 5)}
    assert hits([left, *FILLER[:3], right], [span], 4) == {}
    # When one chunk is enough, a neighbour that only touches the span is not a hit chunk.
    whole = text_chunk(90, 210)
    assert hits([left, whole], [span], 10) == {"S1": (2,)}


def test_a_table_span_is_hit_by_the_chunk_of_its_table_that_prints_its_values() -> None:
    span = AlignedSpan("S1", PAPER, 2, table_id=TABLE, tokens=value_tokens("Baseline 120.5 24.1"))
    assert span.size == len("baseline") + len("120.5") + len("24.1")

    row = RankedChunk(PAPER, table_id=TABLE, text="Table 1: x.\nBaseline | FVD: 120.5 | PSNR: 24.1")
    other_rows = RankedChunk(PAPER, table_id=TABLE, text="WorldSim | FVD: 94.1 | PSNR: 26.3")
    other_table = RankedChunk(PAPER, table_id=uuid4(), text=row.text)
    in_text = text_chunk(0, 10_000)

    assert hits([row], [span], 10) == {"S1": (1,)}
    assert hits([other_rows, other_table, in_text], [span], 10) == {}
    assert value_tokens("FVD: 120.5 | (PSNR)  24.1%") == ("fvd", "120.5", "psnr", "24.1%")


# --------------------------------------------------------------------------- metrics
def test_scores_follow_the_definitions() -> None:
    essential = text_span("S1", 100, 200, relevance=2)
    supplementary = text_span("S2", 1000, 1100, relevance=1)
    ranked = [FILLER[0], text_chunk(1000, 1100), FILLER[1], text_chunk(100, 200), *FILLER[2:8]]

    scores = score_question("GQ-0001", ranked, [essential, supplementary])

    assert scores.recall == {1: 0.0, 3: 0.5, 5: 1.0, 10: 1.0}
    assert scores.precision == {5: 2 / 5, 10: 2 / 10}
    assert scores.first_hit_rank == 2
    assert scores.reciprocal_rank == 0.5
    dcg = (2**1 - 1) / math.log2(2 + 1) + (2**2 - 1) / math.log2(4 + 1)
    ideal = (2**2 - 1) / math.log2(1 + 1) + (2**1 - 1) / math.log2(2 + 1)
    assert scores.ndcg == pytest.approx(dcg / ideal)
    assert scores.missed == ()
    assert scores.counterevidence_recall is None
    assert scores.value("recall@10") == 1.0
    assert scores.value("mrr") == 0.5
    assert scores.as_json()["ndcg@10"] == round(dcg / ideal, 4)


def test_a_perfect_ranking_scores_one_and_an_empty_one_zero() -> None:
    spans = [text_span("S1", 100, 200), text_span("S2", 1000, 1100, relevance=1)]

    perfect = score_question("q", [text_chunk(100, 200), text_chunk(1000, 1100)], spans)
    assert (perfect.recall[10], perfect.reciprocal_rank, perfect.ndcg) == (1.0, 1.0, 1.0)
    # Precision divides by k, not by what was returned.
    assert perfect.precision == {5: 0.4, 10: 0.2}

    nothing = score_question("q", [], spans)
    assert (nothing.recall[10], nothing.reciprocal_rank, nothing.ndcg) == (0.0, 0.0, 0.0)
    assert nothing.first_hit_rank is None
    assert nothing.missed == ("S1", "S2")

    # One chunk that holds both spans cannot score above one.
    both = score_question("q", [text_chunk(0, 2000)], spans)
    assert both.ndcg == 1.0
    assert both.recall[1] == 1.0


def test_only_the_top_ten_count_for_the_rank_metrics() -> None:
    span = text_span("S1", 100, 200)
    late = score_question("q", [*FILLER[:10], text_chunk(100, 200)], [span])
    assert (late.recall[10], late.reciprocal_rank, late.ndcg) == (0.0, 0.0, 0.0)


def test_a_span_that_could_not_be_aligned_counts_as_missed() -> None:
    aligned = text_span("S1", 100, 200)
    lost = AlignedSpan("S2", PAPER, 2)

    scores = score_question("q", [text_chunk(100, 200)], [aligned, lost])

    assert lost.size == 0
    assert scores.recall[10] == 0.5
    assert scores.missed == ("S2",)


def test_counterevidence_recall_is_reported_on_its_own() -> None:
    supporting = text_span("S1", 100, 200)
    against = text_span("S2", 1000, 1100, relevance=1, counterevidence=True)

    found = score_question("q", [text_chunk(1000, 1100)], [supporting, against])
    missed = score_question("q", [text_chunk(100, 200)], [supporting, against])

    assert found.counterevidence_recall == 1.0
    assert missed.counterevidence_recall == 0.0
    assert missed.recall[10] == 0.5


# ----------------------------------------------------------------------- aggregation
def test_the_bootstrap_interval_is_deterministic_and_brackets_the_mean() -> None:
    values = [1.0, 1.0, 0.5, 0.0, 1.0, 0.5, 1.0, 0.0, 1.0, 1.0]

    estimate = bootstrap_mean(values)

    assert estimate is not None
    assert estimate == bootstrap_mean(values)
    assert estimate.mean == pytest.approx(0.7)
    assert 0.0 <= estimate.low < estimate.mean < estimate.high <= 1.0
    assert estimate.n == 10
    assert estimate.as_json() == {
        "mean": 0.7,
        "ci95_low": round(estimate.low, 4),
        "ci95_high": round(estimate.high, 4),
        "n": 10,
    }
    constant = bootstrap_mean([1.0] * 8)
    assert constant is not None
    assert (constant.low, constant.high) == (1.0, 1.0)
    single = bootstrap_mean([0.25])
    assert single is not None
    assert (single.mean, single.low, single.high, single.n) == (0.25, 0.25, 0.25, 1)
    assert bootstrap_mean([]) is None


def test_two_runs_are_compared_question_by_question() -> None:
    baseline = [0.0, 0.5, 1.0, 0.5, 0.0, 1.0]
    better = [value + 0.25 for value in baseline]

    difference = paired_difference(baseline, better)

    # Every question improved by the same amount: no uncertainty about the difference.
    assert difference is not None
    assert (difference.mean, difference.low, difference.high) == (0.25, 0.25, 0.25)
    same = paired_difference(baseline, baseline)
    assert same is not None
    assert same.mean == 0.0
    with pytest.raises(ValueError, match="same questions"):
        paired_difference(baseline, better[:-1])


def test_a_summary_has_every_metric_and_leaves_out_what_does_not_apply() -> None:
    span = text_span("S1", 100, 200)
    scores = [
        score_question("a", [text_chunk(100, 200)], [span]),
        score_question("b", [FILLER[0]], [span]),
    ]

    summary = summarize(scores, resamples=200)

    assert summary["recall@10"] is not None
    assert summary["recall@10"]["mean"] == 0.5
    assert summary["recall@10"]["n"] == 2
    assert summary["mrr"] is not None
    assert summary["mrr"]["mean"] == 0.5
    assert set(summary) >= {"recall@1", "recall@5", "precision@5", "precision@10", "ndcg@10"}
    assert summary["counterevidence_recall"] is None
    assert percentile([10.0, 20.0, 30.0], 0.5) == 20.0
    assert percentile([], 0.5) is None


# ------------------------------------------------------------------- question files
def _question() -> dict[str, Any]:
    return json.loads((FIXTURE / "GQ-9001.json").read_text("utf-8"))  # type: ignore[no-any-return]


def test_the_fixture_benchmark_loads_and_matches_the_question_schema() -> None:
    questions = load_questions(FIXTURE)

    assert [question.question_id for question in questions] == [
        f"GQ-{number}" for number in range(9001, 9012)
    ]
    assert sum(1 for question in questions if question.scored_for_retrieval) == 10
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text("utf-8")))
    for path in sorted(FIXTURE.glob("*.json")):
        validator.validate(json.loads(path.read_text("utf-8")))

    first = questions[0]
    assert first.relevance("S1") == 2
    assert first.relevance("S2") == 1
    assert questions[9].counterevidence_ids == frozenset({"S2"})
    assert questions[10].negative_answer.is_negative is True


def test_the_fixture_names_the_generated_test_papers_by_their_hash() -> None:
    expected = {
        "FIX-WORLDSIM": hashlib.sha256(sample_paper()).hexdigest(),
        "FIX-DREAMFLOW": hashlib.sha256(second_paper()).hexdigest(),
    }
    for question in load_questions(FIXTURE):
        for span in question.gold_spans:
            reference = span.paper_version
            assert reference.sha256 == expected[reference.corpus_paper_id], question.question_id


def test_the_relational_fixture_matches_the_schema_and_the_generated_papers() -> None:
    questions = load_questions(GRAPH_FIXTURE)

    assert [question.question_id for question in questions] == [
        f"GQ-{number}" for number in range(9101, 9106)
    ]
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text("utf-8")))
    for path in sorted(GRAPH_FIXTURE.glob("*.json")):
        validator.validate(json.loads(path.read_text("utf-8")))
    papers = {
        "FIX-WORLDSIM": sample_paper(),
        "FIX-DREAMFLOW": second_paper(),
        **{f"FIX-{name.upper()}": data for name, data in citing_papers().items()},
    }
    expected = {name: hashlib.sha256(data).hexdigest() for name, data in papers.items()}
    for question in questions:
        for span in question.gold_spans:
            reference = span.paper_version
            assert reference.sha256 == expected[reference.corpus_paper_id], question.question_id
    lineage = [q for q in questions if q.category == "citation_lineage"]
    assert len(lineage) == 3


def test_the_corpus_level_fixture_matches_the_schema_and_the_generated_papers() -> None:
    questions = load_questions(GRAPHRAG_FIXTURE)

    assert [question.question_id for question in questions] == [
        f"GQ-{number}" for number in range(9201, 9206)
    ]
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text("utf-8")))
    for path in sorted(GRAPHRAG_FIXTURE.glob("*.json")):
        validator.validate(json.loads(path.read_text("utf-8")))
    expected = {
        f"FIX-{name.upper()}": hashlib.sha256(data).hexdigest()
        for name, data in themed_papers().items()
    }
    for question in questions:
        for span in question.gold_spans:
            reference = span.paper_version
            assert reference.sha256 == expected[reference.corpus_paper_id], question.question_id
    assert [q.question_id for q in questions if q.category == "paper_lookup"] == [
        "GQ-9204",
        "GQ-9205",
    ]


@pytest.mark.parametrize(
    "change",
    [
        {"unknown_field": 1},
        {"question_id": "Q1"},
        {"split": "train"},
        {"gold_spans": []},
        {"counterevidence": [{"span_id": "S9", "effect": "qualifies", "note": "x"}]},
        {"negative_answer": {"is_negative": True}},
    ],
)
def test_a_question_file_that_breaks_the_schema_is_refused(change: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        GoldQuestion.model_validate({**_question(), **change})


def test_a_bad_file_stops_the_load_and_names_the_file(tmp_path: Path) -> None:
    with pytest.raises(InvalidInputError, match="no question files"):
        load_questions(tmp_path)
    with pytest.raises(InvalidInputError, match="not a directory"):
        load_questions(tmp_path / "missing")
    (tmp_path / "GQ-0001.json").write_text(json.dumps(_question()), encoding="utf-8")
    (tmp_path / "question.schema.json").write_text("{}", encoding="utf-8")
    assert len(load_questions(tmp_path)) == 1
    (tmp_path / "GQ-0002.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(InvalidInputError, match=r"GQ-0002\.json"):
        load_questions(tmp_path)
