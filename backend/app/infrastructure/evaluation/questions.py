"""Reading gold benchmark files: one JSON file per question (``evaluations/golden_questions``)
and one per contradiction pair (``evaluations/contradiction_pairs``)."""

import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.domain.common.errors import InvalidInputError
from app.domain.evaluation.conflict_pairs import GoldConflictPair
from app.domain.evaluation.questions import GoldQuestion


def _load[T](directory: Path, parse: Callable[[Any], T], what: str) -> list[T]:
    """Every ``*.json`` file under ``directory`` that is not a schema, in file-name order.

    A file that does not match its schema stops the load: a benchmark is used whole or not at
    all.
    """
    if not directory.is_dir():
        raise InvalidInputError(f"not a directory: {directory}")
    items: list[T] = []
    for path in sorted(directory.rglob("*.json")):
        if path.name.endswith(".schema.json"):
            continue
        try:
            items.append(parse(json.loads(path.read_text("utf-8"))))
        except (ValueError, ValidationError) as error:
            raise InvalidInputError(f"{path.name} is not a valid gold {what}: {error}") from error
    if not items:
        raise InvalidInputError(f"no {what} files in {directory}")
    return items


def load_questions(directory: Path) -> list[GoldQuestion]:
    """Every gold question file under ``directory``."""
    return _load(directory, GoldQuestion.model_validate, "question")


def load_pairs(directory: Path) -> list[GoldConflictPair]:
    """Every gold contradiction pair file under ``directory``."""
    return _load(directory, GoldConflictPair.model_validate, "contradiction pair")
