"""Choosing retrieval paths for a question (router-1)."""

import pytest

from app.domain.research.planning import Intent
from app.domain.research.routing import (
    OPTIONAL_PATHS,
    NamedEntity,
    PathRequest,
    QuestionSignals,
    RetrievalPath,
    parse_paths,
    propose,
    route,
)
from app.domain.vocabulary import EntityType

TEXT = RetrievalPath.TEXT
STRUCTURED = RetrievalPath.STRUCTURED
GRAPH = RetrievalPath.GRAPH
LOCAL = RetrievalPath.GRAPHRAG_LOCAL
GLOBAL = RetrievalPath.GRAPHRAG_GLOBAL
EVERYTHING = PathRequest.routed(OPTIONAL_PATHS)

FVD = NamedEntity("FVD", EntityType.METRIC)
KINETICS = NamedEntity("Kinetics-600", EntityType.DATASET)
VIDEO_PREDICTION = NamedEntity("video prediction", EntityType.TASK)


def paths(question: str, signals: QuestionSignals) -> set[RetrievalPath]:
    return set(propose(question, signals))


@pytest.mark.parametrize(
    ("question", "signals", "expected"),
    [
        # A lookup in one paper's text stays on text, whatever it names.
        (
            "What does WorldSim condition on?",
            QuestionSignals(Intent.SINGLE_PAPER, papers_named=1, entities=(VIDEO_PREDICTION,)),
            {TEXT},
        ),
        (
            "How long does training take?",
            QuestionSignals(Intent.CORPUS),
            {TEXT},
        ),
        # A metric's value is a reported result, even for one paper.
        (
            "What FVD does WorldSim report on Kinetics-600?",
            QuestionSignals(Intent.SINGLE_PAPER, papers_named=1, entities=(FVD, KINETICS)),
            {TEXT, STRUCTURED},
        ),
        (
            "Compare WorldSim and DreamFlow",
            QuestionSignals(Intent.COMPARISON, papers_named=2),
            {TEXT, STRUCTURED},
        ),
        (
            "What is the best result on Kinetics-600?",
            QuestionSignals(Intent.CORPUS, entities=(KINETICS,)),
            {TEXT, STRUCTURED},
        ),
        # Citations of a named paper go to the graph, even when only that paper is named.
        (
            "Which works does WorldSim build on?",
            QuestionSignals(Intent.SINGLE_PAPER, papers_named=1, citation_cue=True),
            {TEXT, GRAPH},
        ),
        (
            "Which papers use Kinetics-600?",
            QuestionSignals(Intent.CORPUS, entities=(KINETICS,)),
            {TEXT, GRAPH},
        ),
        # What the papers say about named entities: their communities.
        (
            "How do the papers evaluate video prediction?",
            QuestionSignals(Intent.CORPUS, entities=(VIDEO_PREDICTION,)),
            {TEXT, LOCAL},
        ),
        (
            "Summarize the work on Kinetics-600 across the papers",
            QuestionSignals(Intent.CORPUS, entities=(KINETICS,)),
            {TEXT, LOCAL},
        ),
        # The corpus as a whole, with nothing named: the community reports.
        (
            "What are the main themes across the papers?",
            QuestionSignals(Intent.CORPUS),
            {TEXT, GLOBAL},
        ),
        # A named paper as a landmark: the question is about the papers around it.
        (
            "What do the papers related to LaneGen measure?",
            QuestionSignals(Intent.SINGLE_PAPER, papers_named=1),
            {TEXT, LOCAL},
        ),
        # Naming a paper makes a corpus question a cross-paper one; no global search.
        (
            "What are the main themes of WorldSim and DreamFlow?",
            QuestionSignals(Intent.CROSS_PAPER, papers_named=2),
            {TEXT},
        ),
    ],
)
def test_the_rules_choose_paths_by_the_shape_of_the_question(
    question: str, signals: QuestionSignals, expected: set[RetrievalPath]
) -> None:
    assert paths(question, signals) == expected


def test_graphrag_is_never_proposed_for_a_question_about_one_paper() -> None:
    for question in (
        "Summarize the themes of WorldSim",
        "How do the authors of WorldSim evaluate video prediction?",
        "What is the overall approach of WorldSim to Kinetics-600?",
    ):
        signals = QuestionSignals(
            Intent.SINGLE_PAPER, papers_named=1, entities=(KINETICS, VIDEO_PREDICTION)
        )
        assert not paths(question, signals) & {LOCAL, GLOBAL, GRAPH}, question


def test_only_enabled_or_required_paths_run_and_the_proposal_is_recorded() -> None:
    question = "Which papers use Kinetics-600?"
    signals = QuestionSignals(Intent.CORPUS, entities=(KINETICS,))

    nothing_enabled = route(question, signals, PathRequest())
    assert nothing_enabled.paths == (TEXT,)
    assert nothing_enabled.proposed == (TEXT, GRAPH)
    assert "Kinetics-600" in nothing_enabled.reasons[GRAPH]

    enabled = route(question, signals, PathRequest.routed({STRUCTURED, GRAPH}))
    assert enabled.paths == (TEXT, GRAPH)

    required = route(question, signals, PathRequest.exactly({GLOBAL}))
    assert required.paths == (TEXT, GLOBAL)
    assert required.uses(GLOBAL)
    assert not required.uses(GRAPH)

    both = route(question, signals, PathRequest.routed({GRAPH}, required={STRUCTURED}))
    assert both.paths == (TEXT, STRUCTURED, GRAPH)
    assert both.as_json() == {
        "router": "router-1",
        "paths": ["text", "structured", "graph"],
        "proposed": ["text", "graph"],
        "reasons": {
            "text": "every question searches the text",
            "structured": "required by the request",
            "graph": "asks which papers connect to Kinetics-600",
        },
        "required": ["structured"],
        "enabled": ["graph"],
    }


def test_text_is_implied_and_never_listed_as_a_request() -> None:
    request = PathRequest.routed({TEXT, GRAPH}, required={TEXT})
    assert request.required == frozenset()
    assert request.enabled == {GRAPH}
    assert route("anything", QuestionSignals(Intent.CORPUS), EVERYTHING).paths[0] is TEXT


def test_paths_are_read_from_a_setting() -> None:
    assert parse_paths("") == frozenset()
    assert parse_paths(" Structured , graph,text ") == {STRUCTURED, GRAPH}
    with pytest.raises(ValueError, match="unknown retrieval paths: drift"):
        parse_paths("structured,drift")
