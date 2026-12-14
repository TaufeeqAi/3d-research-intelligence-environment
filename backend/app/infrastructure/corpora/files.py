"""Reading a seed corpus file (``evaluations/corpora/*.json``)."""

import json
from pathlib import Path

from pydantic import ValidationError

from app.domain.common.errors import InvalidInputError
from app.domain.library.corpus import Corpus


def load_corpus(path: Path) -> Corpus:
    try:
        text = path.read_text("utf-8")
    except OSError as error:
        raise InvalidInputError(f"cannot read the corpus file {path}: {error.strerror}") from error
    try:
        return Corpus.model_validate(json.loads(text))
    except (ValueError, ValidationError) as error:
        raise InvalidInputError(f"{path.name} is not a valid corpus: {error}") from error
