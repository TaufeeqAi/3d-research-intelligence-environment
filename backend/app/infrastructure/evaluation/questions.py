"""Reading gold question files: one JSON file per question (``evaluations/golden_questions``)."""

import json
from pathlib import Path

from pydantic import ValidationError

from app.domain.common.errors import InvalidInputError
from app.domain.evaluation.questions import GoldQuestion


def load_questions(directory: Path) -> list[GoldQuestion]:
    """Every ``*.json`` question file under ``directory``, in file-name order.

    A file that does not match the question schema stops the load: a benchmark is used whole
    or not at all.
    """
    if not directory.is_dir():
        raise InvalidInputError(f"not a directory: {directory}")
    questions: list[GoldQuestion] = []
    for path in sorted(directory.rglob("*.json")):
        if path.name.endswith(".schema.json"):
            continue
        try:
            questions.append(GoldQuestion.model_validate(json.loads(path.read_text("utf-8"))))
        except (ValueError, ValidationError) as error:
            raise InvalidInputError(f"{path.name} is not a valid gold question: {error}") from error
    if not questions:
        raise InvalidInputError(f"no question files in {directory}")
    return questions
