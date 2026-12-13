"""Chunking, keyword weights, identifiers, query planning and the checks on drafted statements.

These are the parts of retrieval and answering that need no database, index or model.
"""

import itertools
from uuid import uuid4

import pytest

from app.domain.documents.locate import locate_within
from app.domain.documents.parsed import (
    PageInfo,
    ParsedCell,
    ParsedDocument,
    ParsedSection,
    ParsedTable,
)
from app.domain.documents.sentences import paragraph_ranges, sentence_ranges
from app.domain.library.models import CellRef
from app.domain.research.planning import (
    MAX_SUBQUERIES,
    Intent,
    PaperRef,
    RuleBasedPlanner,
    short_name,
)
from app.domain.research.validation import (
    is_table_row,
    is_verbatim,
    match_rows,
    region_cells,
    region_text,
)
from app.domain.retrieval.chunking import (
    ChunkingSettings,
    chunk_document,
    table_lines,
)
from app.domain.retrieval.lexical import Bm25Encoder, term_index, terms
from app.domain.retrieval.models import (
    EmbedderIdentity,
    RetrievalMode,
    chunk_id,
    collection_name,
    point_id,
)
from app.domain.vocabulary import ChunkType, SectionKind
from app.infrastructure.parsing.pdf import PdfLayoutParser
from tests.support.pdf import sample_paper


@pytest.fixture(scope="module")
def document() -> ParsedDocument:
    return PdfLayoutParser().parse(sample_paper())


def _plain(text: str, sections: tuple[ParsedSection, ...] = ()) -> ParsedDocument:
    """A one-page document with the given text layer."""
    return ParsedDocument(
        parser_name="test",
        parser_version="1",
        text=text,
        pages=(PageInfo(1, 612, 792, 0, len(text)),),
        lines=(),
        sections=sections,
    )


def _table(rows: int) -> ParsedTable:
    cells = [
        ParsedCell(0, 0, "Method", is_header=True),
        ParsedCell(0, 1, "FVD", is_header=True),
    ]
    for row in range(1, rows + 1):
        cells += [ParsedCell(row, 0, f"Model {row}"), ParsedCell(row, 1, f"{100 + row}.5")]
    return ParsedTable(0, "Table 3", "Table 3: Many models.", 1, None, tuple(cells))


# -------------------------------------------------------------------------- sentences
def test_sentences_are_exact_slices_and_abbreviations_do_not_end_them() -> None:
    text = (
        "We follow Ha et al. (2018) closely. Results are in Fig. 3 and Table 2.\n\n"
        "A paragraph without a full stop\n\n  Is this the last one? Yes."
    )
    found = [text[start:end] for start, end in sentence_ranges(text, 0, len(text))]
    assert found == [
        "We follow Ha et al. (2018) closely.",
        "Results are in Fig. 3 and Table 2.",
        "A paragraph without a full stop",
        "Is this the last one?",
        "Yes.",
    ]


def test_ranges_stay_inside_the_requested_part() -> None:
    text = "First one. Second one. Third one."
    start = text.index("Second")
    assert [text[a:b] for a, b in sentence_ranges(text, start, len(text))] == [
        "Second one.",
        "Third one.",
    ]
    assert list(paragraph_ranges("  \n\n  ", 0, 6)) == []


# --------------------------------------------------------------------------- chunking
def test_text_chunks_are_exact_slices_of_one_section(document: ParsedDocument) -> None:
    chunks = chunk_document(document)

    assert [chunk.ordinal for chunk in chunks] == list(range(len(chunks)))
    text_chunks = [chunk for chunk in chunks if chunk.chunk_type is ChunkType.TEXT]
    assert len(text_chunks) >= 6
    for chunk in text_chunks:
        assert chunk.char_start is not None
        assert chunk.char_end is not None
        # What makes a quotation from a chunk locatable again (locator rule R3).
        assert document.text[chunk.char_start : chunk.char_end] == chunk.text
        first = document.section_at(chunk.char_start)
        last = document.section_at(chunk.char_end - 1)
        assert first == last
        assert (first.ordinal if first else None) == chunk.section_ordinal
        assert chunk.page_start == document.page_at(chunk.char_start)

    by_heading = {chunk.heading: chunk for chunk in text_chunks}
    assert by_heading["Method"].section_kind is SectionKind.METHOD
    # The heading names the section; it is not repeated in the content.
    assert by_heading["Method"].text.startswith("WorldSim encodes each frame")
    assert by_heading["Limitations"].page_start == 2
    assert SectionKind.REFERENCES not in {chunk.section_kind for chunk in chunks}
    assert not any("Video prediction with transformers" in chunk.text for chunk in chunks)


def test_a_table_is_one_chunk_with_its_headers_next_to_the_values(
    document: ParsedDocument,
) -> None:
    [table] = [c for c in chunk_document(document) if c.chunk_type is ChunkType.TABLE]

    assert table.text.splitlines() == [
        "Table 1: Video prediction on Kinetics-600.",
        "Baseline | FVD: 120.5 | PSNR: 24.1",
        "WorldSim | FVD: 94.1 | PSNR: 26.3",
    ]
    assert (table.char_start, table.char_end) == (None, None)
    assert table.table_ordinal == document.tables[0].ordinal
    assert table.heading == "Experiments"
    assert table.page_start == table.page_end == 1


def test_chunking_is_deterministic_and_versioned(document: ParsedDocument) -> None:
    assert chunk_document(document) == chunk_document(document)
    default = ChunkingSettings()
    assert default.version == "section-sentence-1:1200:1800:240"
    assert ChunkingSettings(target_characters=800).version != default.version


def test_a_long_section_is_cut_at_sentences_with_overlap() -> None:
    sentences = [f"Sentence number {n} describes one result of the study." for n in range(60)]
    text = " ".join(sentences)
    settings = ChunkingSettings(target_characters=400, max_characters=600, overlap_characters=120)

    chunks = chunk_document(_plain(text), settings)

    assert len(chunks) > 5
    longest = max(len(sentence) for sentence in sentences)
    for chunk in chunks:
        assert len(chunk.text) <= settings.target_characters
        assert chunk.text.startswith("Sentence number")
        assert chunk.text.endswith("of the study.")
    for previous, following in itertools.pairwise(chunks):
        assert previous.char_start is not None and previous.char_end is not None  # noqa: PT018
        assert following.char_start is not None
        shared = previous.char_end - following.char_start
        # The next chunk starts with the end of the previous one, by whole sentences.
        assert 0 < shared <= settings.overlap_characters + longest
        assert following.char_start > previous.char_start
    assert chunks[0].char_start == 0
    assert chunks[-1].char_end == len(text)


def test_text_without_sentence_ends_is_still_cut_to_size() -> None:
    text = " ".join(["token"] * 900)
    settings = ChunkingSettings(target_characters=400, max_characters=600, overlap_characters=0)

    chunks = chunk_document(_plain(text), settings)

    assert len(chunks) >= 8
    assert all(len(chunk.text) <= settings.max_characters for chunk in chunks)
    assert all(not chunk.text.startswith(" ") for chunk in chunks)
    # Nothing is lost between the pieces.
    assert "".join(chunk.text.replace(" ", "") for chunk in chunks) == text.replace(" ", "")


def test_fragments_without_content_are_not_indexed() -> None:
    assert chunk_document(_plain("3\n\n- 4 -\n\n...")) == []


def test_chunks_do_not_cross_a_section_boundary() -> None:
    first = "Alpha section talks about data collection in detail."
    second = "Beta section talks about model training in detail."
    text = f"{first}\n{second}"
    sections = (
        ParsedSection(0, None, 1, SectionKind.OTHER, 1, 1, 0, len(first) + 1),
        ParsedSection(1, None, 1, SectionKind.METHOD, 1, 1, len(first) + 1, len(text)),
    )

    chunks = chunk_document(_plain(text, sections))

    assert [chunk.text for chunk in chunks] == [first, second]
    assert [chunk.section_ordinal for chunk in chunks] == [0, 1]


def test_a_large_table_is_split_into_chunks_that_each_carry_the_caption() -> None:
    table = _table(40)
    lines = table_lines(table)
    assert lines[0].text == "Table 3: Many models."
    assert lines[0].row is None
    assert lines[1].text == "Model 1 | FVD: 101.5"
    assert lines[1].cells == (CellRef(1, 0), CellRef(1, 1))

    document = ParsedDocument(
        "test", "1", "Some text.", (PageInfo(1, 612, 792, 0, 10),), (), tables=(table,)
    )
    settings = ChunkingSettings(target_characters=200, max_characters=300, overlap_characters=0)
    chunks = [c for c in chunk_document(document, settings) if c.chunk_type is ChunkType.TABLE]

    assert len(chunks) > 1
    rows: list[str] = []
    for chunk in chunks:
        head, *body = chunk.text.splitlines()
        assert head == "Table 3: Many models."
        rows += body
    assert rows == [line.text for line in lines[1:]]


# ---------------------------------------------------------------------------- lexical
def test_terms_fold_case_drop_stopwords_and_keep_hyphenated_names_findable() -> None:
    assert terms("The Kinetics-600 models") == ["kinetic", "600", "kinetics600", "model"]
    assert terms("What is it?") == []
    assert set(terms("Kinetics 600")) < set(terms("Kinetics-600"))
    assert terms("ﬁne-tuned") == ["fine", "tuned", "finetuned"]  # ligature folded


@pytest.mark.parametrize(
    ("word", "stem"),
    [
        ("models", "model"),
        ("reaches", "reach"),
        ("losses", "loss"),
        ("studies", "study"),
        ("analysis", "analysis"),
        ("class", "class"),
        ("bus", "bus"),
        ("frames", "frame"),
    ],
)
def test_plural_forms_share_a_term(word: str, stem: str) -> None:
    assert terms(word) == [stem]


def test_term_hashes_are_stable() -> None:
    assert term_index("worldsim") == term_index("worldsim")
    assert term_index("worldsim") != term_index("dreamflow")
    assert 0 <= term_index("fvd") < 2**32


def test_bm25_weights_saturate_with_frequency_and_shrink_with_length() -> None:
    encoder = Bm25Encoder()
    once = encoder.document("latent dynamics")
    often = encoder.document("latent latent latent dynamics")
    position = once.indices.index(term_index("latent"))
    again = often.indices.index(term_index("latent"))

    assert list(once.indices) == sorted(once.indices)
    assert len(once.indices) == len(once.values) == 2
    assert once.values[position] < often.values[again] < encoder.k1 + 1

    padded = encoder.document("latent dynamics " + " ".join(f"filler{n}" for n in range(300)))
    assert padded.values[padded.indices.index(term_index("latent"))] < once.values[position]

    query = encoder.query("Latent dynamics of latent models")
    assert set(query.values) == {1.0}
    assert len(query.indices) == 3
    assert not encoder.document("the of and")
    assert encoder.version == "bm25-hash32-1:1.2:0.75:160.0"
    assert Bm25Encoder(b=0.5).version != encoder.version


# ------------------------------------------------------------------------ identifiers
def test_chunk_and_point_identifiers_are_functions_of_their_inputs() -> None:
    run = uuid4()
    first = chunk_id(run, "v1", 0)
    assert first == chunk_id(run, "v1", 0)
    assert (
        len({first, chunk_id(run, "v1", 1), chunk_id(run, "v2", 0), chunk_id(uuid4(), "v1", 0)})
        == 4
    )
    assert point_id(first, "a:b:1:384") == point_id(first, "a:b:1:384")
    assert point_id(first, "a:b:1:384") != point_id(first, "a:b:2:384")


def test_every_embedding_identity_has_its_own_collection() -> None:
    hashing = EmbedderIdentity("builtin", "feature-hashing", "1", 384)
    name = collection_name("research", hashing, "bm25-1")

    assert name.startswith("research_chunks_")
    assert name == collection_name("research", hashing, "bm25-1")
    variants = [
        (EmbedderIdentity("builtin", "feature-hashing", "2", 384), "bm25-1"),
        (EmbedderIdentity("builtin", "feature-hashing", "1", 768), "bm25-1"),
        (EmbedderIdentity("http", "feature-hashing", "1", 384), "bm25-1"),
        (hashing, "bm25-2"),
    ]
    others = {collection_name("research", identity, sparse) for identity, sparse in variants}
    assert len(others | {name}) == 5
    assert hashing.key == "builtin:feature-hashing:1:384"


# --------------------------------------------------------------------------- planning
WORLDSIM = PaperRef(uuid4(), "WorldSim: Latent Video World Models", ("10.5555/worldsim.2026",))
DREAMFLOW = PaperRef(uuid4(), "DreamFlow: Diffusion World Models for Driving")
PAPERS = (WORLDSIM, DREAMFLOW)


def _plan(question: str, mode: RetrievalMode = RetrievalMode.HYBRID):  # type: ignore[no-untyped-def]
    return RuleBasedPlanner().plan(question, PAPERS, mode)


def test_a_paper_is_recognised_by_its_name_title_or_identifier() -> None:
    for question in (
        "What FVD does WorldSim reach?",
        "Summarise worldsim: latent video world models.",
        "What does 10.5555/WorldSim.2026 propose?",
    ):
        plan = _plan(question)
        assert plan.intent is Intent.SINGLE_PAPER, question
        assert plan.mentioned_papers == (WORLDSIM.paper_id,)
        assert all(query.paper_ids == frozenset({WORLDSIM.paper_id}) for query in plan.queries)

    # A longer word that starts the same way is another name.
    assert _plan("What does WorldSimulator do?").mentioned_papers == ()


def test_a_question_with_several_parts_is_searched_part_by_part() -> None:
    plan = _plan("Which dataset does WorldSim use and how many frames does it predict?")

    assert [query.text for query in plan.queries] == [
        "Which dataset does WorldSim use",
        "how many frames does it predict",
    ]
    assert {query.paper_ids for query in plan.queries} == {frozenset({WORLDSIM.paper_id})}
    # "and" between two things is not a second question.
    assert len(_plan("What are the strengths and weaknesses of latent models?").queries) == 1


def test_several_named_papers_get_a_search_each_and_one_together() -> None:
    plan = _plan("What do WorldSim and DreamFlow evaluate on?")

    assert plan.intent is Intent.CROSS_PAPER
    assert [query.paper_ids for query in plan.queries] == [
        frozenset({WORLDSIM.paper_id}),
        frozenset({DREAMFLOW.paper_id}),
        frozenset({WORLDSIM.paper_id, DREAMFLOW.paper_id}),
    ]
    assert _plan("Does WorldSim outperform DreamFlow?").intent is Intent.COMPARISON


def test_questions_without_a_named_paper_search_the_whole_scope() -> None:
    plan = _plan("Which methods are compared on driving data?")
    assert plan.intent is Intent.COMPARISON
    assert plan.queries[0].paper_ids is None
    assert _plan("How are latent states predicted?").intent is Intent.CORPUS
    assert _plan("How are latent states predicted?").planner == "rules-2"


def test_a_paper_named_as_a_landmark_does_not_narrow_the_search() -> None:
    plan = _plan("What do the papers related to WorldSim measure?")

    assert plan.intent is Intent.CORPUS
    assert plan.mentioned_papers == (WORLDSIM.paper_id,)
    assert [query.paper_ids for query in plan.queries] == [None]
    assert _plan("Which works are similar to DreamFlow?").queries[0].paper_ids is None


def test_a_quoted_phrase_asks_for_keyword_search() -> None:
    assert _plan('Who uses "classifier-free guidance"?').mode is RetrievalMode.KEYWORD
    assert _plan("Who uses classifier-free guidance?").mode is RetrievalMode.HYBRID
    assert _plan("Who uses guidance?", RetrievalMode.DENSE).mode is RetrievalMode.DENSE


def test_the_number_of_searches_is_bounded() -> None:
    question = "; ".join(f"what is reported about topic number {n}" for n in range(12))
    assert len(_plan(question).queries) == MAX_SUBQUERIES
    plan = _plan("How are latent states predicted?")
    assert plan.as_json()["queries"] == [
        {"text": "How are latent states predicted?", "paper_ids": None}
    ]


@pytest.mark.parametrize(
    ("title", "name"),
    [
        ("WorldSim: Latent Video World Models", "WorldSim"),
        ("Genie 2 – A Large-Scale Foundation World Model", "Genie 2"),
        ("Attention Is All You Need", None),
        ("A Survey Of Many Different Things: Part One", None),
        ("AI: A Modern Approach", None),
    ],
)
def test_the_short_name_is_the_part_before_the_titles_colon(title: str, name: str | None) -> None:
    assert short_name(title) == name


# ------------------------------------------------------------- checks on a statement
def test_a_quotation_of_table_rows_is_matched_to_whole_rows(document: ParsedDocument) -> None:
    table = document.tables[0]

    [row] = match_rows(table, "WorldSim | FVD: 94.1 | PSNR: 26.3")
    assert row.text == "WorldSim | FVD: 94.1 | PSNR: 26.3"
    both = match_rows(
        table, "Baseline | FVD: 120.5 | PSNR: 24.1\nWorldSim | FVD: 94.1 | PSNR: 26.3"
    )
    assert [line.row for line in both] == [1, 2]
    # Part of a row cites the row; a short fragment or a changed value cites nothing.
    assert [line.row for line in match_rows(table, "FVD: 94.1 | PSNR: 26.3")] == [2]
    assert match_rows(table, "PSNR: 26.3") == []
    assert match_rows(table, "WorldSim | FVD: 49.1 | PSNR: 26.3") == []
    assert match_rows(table, "Table 1: Video prediction on Kinetics-600.") == []

    cells = region_cells(table, [row])
    assert cells == (
        CellRef(0, 0), CellRef(0, 1), CellRef(0, 2), CellRef(2, 0), CellRef(2, 1), CellRef(2, 2),
    )  # fmt: skip
    assert region_text(table, cells) == "Method FVD PSNR WorldSim 94.1 26.3"
    assert is_table_row("WorldSim | FVD: 94.1 | PSNR: 26.3", [row])
    assert not is_table_row("WorldSim has an FVD of 94.1", [row])


def test_a_statement_is_verbatim_only_if_it_adds_nothing_to_its_quotation() -> None:
    quotation = "WorldSim achieves an FVD of 94.1 on\nKinetics-600, outperforming the baseline."
    assert is_verbatim("WorldSim achieves an FVD of 94.1 on Kinetics-600", [quotation])
    assert is_verbatim("outperforming the baseline.", ["something else", quotation])
    assert not is_verbatim("WorldSim achieves the best FVD of 94.1 on Kinetics-600", [quotation])
    assert not is_verbatim("", [quotation])
    assert not is_verbatim("WorldSim achieves an FVD of 94.1", [])


def test_a_quotation_is_located_only_inside_the_passage_it_names(
    document: ParsedDocument,
) -> None:
    quote = "WorldSim reaches an FVD of 94.1 on Kinetics-600."
    abstract = next(s for s in document.sections if s.heading == "Abstract")
    method = next(s for s in document.sections if s.heading == "Method")

    match = locate_within(document, quote, abstract.text_start, abstract.text_end)
    assert match is not None
    assert abstract.text_start <= match.char_start < match.char_end <= abstract.text_end
    assert " ".join(match.exact_text.split()) == quote
    assert match.page_start == 1
    assert match.bounding_boxes

    assert locate_within(document, quote, method.text_start, method.text_end) is None
    assert locate_within(document, "FVD of", abstract.text_start, abstract.text_end) is None
