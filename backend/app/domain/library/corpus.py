"""A seed corpus: a named list of public papers to load into a workspace, as stored in
``evaluations/corpora``. The fields mirror ``corpus.schema.json``; a file that the schema
accepts loads here, and one with an unknown field does not.

Each entry names an arXiv paper by its identifier and the title a person expects it to have.
Before anything is downloaded the title is compared with the one arXiv records, so a mistyped
identifier is reported instead of silently loading some other paper.
"""

import re
import unicodedata
from dataclasses import dataclass
from datetime import date
from typing import Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.domain.common.errors import InvalidInputError
from app.domain.library.identifiers import normalize_identifier
from app.domain.vocabulary import PaperIdentifierScheme

_NOT_WORD = re.compile(r"[\W_]+")


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CorpusEntry(_Model):
    # Without a version suffix: the newest version is loaded, and recorded with the paper.
    arxiv_id: str = Field(min_length=1)
    title: str = Field(min_length=1)

    @field_validator("arxiv_id")
    @classmethod
    def _identifier(cls, value: str) -> str:
        try:
            normalized = normalize_identifier(PaperIdentifierScheme.ARXIV_ID, value).value
        except InvalidInputError as error:
            raise ValueError(error.detail) from error
        if normalized != value:
            raise ValueError(
                f"write the arXiv identifier as '{normalized}' (no prefix, no version suffix)"
            )
        return value


class Corpus(_Model):
    name: str = Field(min_length=1)
    description: str = Field(min_length=1)
    papers: tuple[CorpusEntry, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique(self) -> Self:
        seen: set[str] = set()
        for entry in self.papers:
            if entry.arxiv_id in seen:
                raise ValueError(f"{entry.arxiv_id} is listed more than once")
            seen.add(entry.arxiv_id)
        return self


@dataclass(frozen=True, slots=True)
class SourceRecord:
    """What the public source records for one paper: its newest version and where to get it."""

    arxiv_id: str
    version: str  # "v2"
    title: str
    pdf_url: str
    abstract_url: str
    # The day the first version appeared, which gives the paper its year, and the day the
    # newest one did, which is when the version that is loaded was released.
    published: date | None = None
    updated: date | None = None

    @property
    def versioned_id(self) -> str:
        return f"{self.arxiv_id}{self.version}"


def title_key(title: str) -> str:
    """The comparison form of a title: compatibility-normalized, case-folded, with every run of
    punctuation and whitespace reduced to one space. Titles on arXiv wrap across lines and differ
    from the printed title in punctuation, never in their words."""
    folded = unicodedata.normalize("NFKC", title).casefold()
    return " ".join(_NOT_WORD.sub(" ", folded).split())


def titles_match(expected: str, recorded: str) -> bool:
    return title_key(expected) == title_key(recorded)
