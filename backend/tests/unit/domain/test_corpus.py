"""Seed corpus files (``evaluations/corpora``) and the title check made before a download."""

import json
from pathlib import Path
from typing import Any

import jsonschema
import pytest
from pydantic import ValidationError

from app.domain.common.errors import InvalidInputError
from app.domain.library.corpus import Corpus, title_key, titles_match
from app.infrastructure.corpora.files import load_corpus

CORPORA = Path(__file__).resolve().parents[4] / "evaluations" / "corpora"
SCHEMA = json.loads((CORPORA / "corpus.schema.json").read_text("utf-8"))


def corpus_files() -> list[Path]:
    return sorted(path for path in CORPORA.glob("*.json") if not path.name.endswith(".schema.json"))


def valid() -> dict[str, Any]:
    return {
        "name": "tiny",
        "description": "Two papers.",
        "papers": [
            {"arxiv_id": "1803.10122", "title": "World Models"},
            {"arxiv_id": "hep-th/9901001", "title": "An old-style identifier"},
        ],
    }


@pytest.mark.parametrize("path", corpus_files(), ids=lambda path: path.name)
def test_every_corpus_file_matches_the_schema_and_the_model(path: Path) -> None:
    data = json.loads(path.read_text("utf-8"))
    jsonschema.validate(data, SCHEMA)
    corpus = load_corpus(path)
    assert len(corpus.papers) >= 20
    assert corpus.name == path.stem


def test_a_valid_corpus_passes_both() -> None:
    jsonschema.validate(valid(), SCHEMA)
    assert Corpus.model_validate(valid()).papers[1].arxiv_id == "hep-th/9901001"


def _changed(change: dict[str, Any]) -> dict[str, Any]:
    data = valid()
    entry = data["papers"][0]
    for key, value in change.items():
        if value is None:
            entry.pop(key)
        else:
            entry[key] = value
    return data


@pytest.mark.parametrize(
    "data",
    [
        pytest.param(_changed({"arxiv_id": "1803.10122v4"}), id="version suffix"),
        pytest.param(_changed({"arxiv_id": "arXiv:1803.10122"}), id="prefix"),
        pytest.param(_changed({"arxiv_id": "1803.101"}), id="too short"),
        pytest.param(_changed({"title": ""}), id="empty title"),
        pytest.param(_changed({"title": None}), id="no title"),
        pytest.param(_changed({"note": "unknown field"}), id="unknown field"),
        pytest.param({**valid(), "papers": []}, id="no papers"),
        pytest.param({"name": "x", "papers": valid()["papers"]}, id="no description"),
    ],
)
def test_the_schema_and_the_model_refuse_the_same_files(data: dict[str, Any]) -> None:
    with pytest.raises(jsonschema.ValidationError):
        jsonschema.validate(data, SCHEMA)
    with pytest.raises(ValidationError):
        Corpus.model_validate(data)


def test_an_identifier_listed_twice_is_refused_by_the_model() -> None:
    data = valid()
    data["papers"].append({"arxiv_id": "1803.10122", "title": "World Models"})
    jsonschema.validate(data, SCHEMA)  # JSON Schema cannot say "unique by one field"
    with pytest.raises(ValidationError, match=r"1803\.10122 is listed more than once"):
        Corpus.model_validate(data)


def test_a_file_that_is_not_a_corpus_is_reported(tmp_path: Path) -> None:
    broken = tmp_path / "broken.json"
    broken.write_text("{", encoding="utf-8")
    with pytest.raises(InvalidInputError, match=r"broken\.json is not a valid corpus"):
        load_corpus(broken)
    with pytest.raises(InvalidInputError, match="cannot read the corpus file"):
        load_corpus(tmp_path / "missing.json")


@pytest.mark.parametrize(
    ("expected", "recorded"),
    [
        ("World Models", "World  Models"),
        (
            "TD-MPC2: Scalable, Robust World Models for Continuous Control",
            "TD-MPC2: Scalable, Robust World Models for\n  Continuous Control",
        ),
        (
            "Transformers are Sample-Efficient World Models",
            "Transformers Are Sample Efficient World Models",
        ),
        ("Diffusion for World Modeling", "Diffusion for World Modeling."),
        ("Ｗorld Models", "World Models"),  # full-width letter, compatibility-normalized
    ],
)
def test_titles_match_regardless_of_case_punctuation_and_line_breaks(
    expected: str, recorded: str
) -> None:
    assert titles_match(expected, recorded)


@pytest.mark.parametrize(
    ("expected", "recorded"),
    [
        ("World Models", "Recurrent World Models Facilitate Policy Evolution"),
        (
            "Mastering Atari with Discrete World Models",
            "Mastering Diverse Domains through World Models",
        ),
        ("TD-MPC2", "TD-MPC"),
    ],
)
def test_titles_with_other_words_do_not_match(expected: str, recorded: str) -> None:
    assert not titles_match(expected, recorded)


def test_the_title_key_keeps_words_and_digits() -> None:
    assert title_key("GAIA-1: A Generative World Model") == "gaia 1 a generative world model"
