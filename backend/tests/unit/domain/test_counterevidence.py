"""The built-in counter-evidence judge (``counter-cues-1``, Evidence Policy rule C7)."""

from datetime import UTC, datetime
from uuid import uuid4

import pytest

from app.domain.research.counterevidence import NONE_FOUND, CueJudge, Relation, contrast_cue
from app.domain.research.models import Passage
from app.domain.retrieval.models import DocumentChunk
from app.domain.vocabulary import ChunkType

STATEMENT = "WorldSim improves FVD on Kinetics-600 with latent dynamics."


def passage(key: str, text: str, chunk_type: ChunkType = ChunkType.TEXT, rank: int = 1) -> Passage:
    chunk = DocumentChunk(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        paper_version_id=uuid4(),
        parse_run_id=uuid4(),
        section_id=None,
        table_id=uuid4() if chunk_type is ChunkType.TABLE else None,
        chunker_version="test",
        ordinal=rank,
        chunk_type=chunk_type,
        section_kind=None,
        heading_text="Results",
        page_start=1,
        page_end=1,
        char_start=0,
        char_end=len(text),
        text=text,
        content_hash="0" * 64,
        created_at=datetime.now(UTC),
        created_by=None,
    )
    return Passage(key, chunk, uuid4(), "A paper", "v1", rank, 1.0 / rank)


@pytest.mark.parametrize(
    ("sentence", "cue"),
    [
        ("However, the gain disappears at high resolution.", "However"),
        ("The method does not generalise to driving.", "does not"),
        ("It fails to converge on long horizons.", "fails to"),
        ("Results hold only when actions are given.", "only when"),
        ("FVD is lower with latent dynamics.", None),
    ],
)
def test_contrast_cues_are_recognised(sentence: str, cue: str | None) -> None:
    assert contrast_cue(sentence) == cue


def test_a_sentence_sharing_the_statement_words_and_a_cue_is_reported_as_qualifying() -> None:
    text = (
        "We evaluate on two datasets. However, WorldSim latent dynamics drift on Kinetics-600 "
        "after many frames, which raises FVD."
    )

    outcome = CueJudge().judge(STATEMENT, [passage("C1", text)], max_findings=3)

    [finding] = outcome.findings
    assert finding.passage_key == "C1"
    assert finding.relation is Relation.QUALIFIES
    assert finding.quote.startswith("However, WorldSim latent dynamics drift")
    assert finding.reason.endswith("not checked by a model.")
    assert outcome.input_tokens == 0


def test_tables_unrelated_sentences_and_cues_without_shared_words_are_ignored() -> None:
    passages = [
        passage("C1", "Method | FVD\nWorldSim | 94.1 however", ChunkType.TABLE),
        passage("C2", "WorldSim improves FVD on Kinetics-600 by a wide margin.", rank=2),
        passage("C3", "However, the robot arm was recalibrated each day.", rank=3),
    ]
    assert CueJudge().judge(STATEMENT, passages, max_findings=3).findings == ()


def test_at_most_the_requested_number_of_findings_strongest_first() -> None:
    weak = "However, WorldSim is slow."
    strong = "However, WorldSim latent dynamics degrade FVD on Kinetics-600."
    passages = [passage("C1", weak, rank=1), passage("C2", strong, rank=2)]

    [only] = CueJudge().judge(STATEMENT, passages, max_findings=1).findings

    assert only.passage_key == "C2"


def test_the_judge_says_what_it_is_and_none_found_names_its_scope() -> None:
    identity = CueJudge().identity
    assert identity.provider == "builtin"
    assert identity.as_json()["prompt_name"] == "counter-cues-1"
    assert "searched scope" in NONE_FOUND
