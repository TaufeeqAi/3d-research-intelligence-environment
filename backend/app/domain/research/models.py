"""What a question-answering run works with: the passages given to a synthesizer, the draft it
returns, and the checked answer (Evidence and Citation Policy §7).

A draft is a proposal. Nothing in it reaches the user as a supported statement until code has
found every quotation in the passage it is attributed to, compared every number, and, where the
statement is not itself a quotation, an independent check has confirmed that the evidence
supports it.
"""

import hashlib
from collections.abc import Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.retrieval.models import DocumentChunk
from app.domain.vocabulary import VerificationStatus


class AnswerStatus(StrEnum):
    ANSWERED = "answered"
    # Some statements are supported, and the synthesizer said what is still missing.
    PARTIALLY_ANSWERED = "partially_answered"
    # Rule C6: the answer says that the evidence was not enough, and what was searched.
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"


class SupportBasis(StrEnum):
    """Why a statement counts as supported by its citations."""

    # The statement is the cited text itself.
    VERBATIM = "verbatim"
    # The statement is the cited table row, written with its column headers.
    TABLE_ROW = "table_row"
    # An independent check (layer V3) judged that the citations support the statement.
    SUPPORT_CHECK = "support_check"


@dataclass(frozen=True, slots=True)
class Passage:
    """One retrieved chunk as it is shown to a synthesizer, under a short key."""

    key: str
    chunk: DocumentChunk
    paper_id: UUID
    paper_title: str
    version_label: str
    rank: int
    score: float

    @property
    def location(self) -> str:
        pages = (
            f"p. {self.chunk.page_start}"
            if self.chunk.page_start == self.chunk.page_end
            else f"pp. {self.chunk.page_start}-{self.chunk.page_end}"
        )
        heading = f", {self.chunk.heading_text}" if self.chunk.heading_text else ""
        return f"{self.paper_title} ({self.version_label}){heading}, {pages}"


@dataclass(frozen=True, slots=True)
class DraftCitation:
    passage_key: str
    quote: str


@dataclass(frozen=True, slots=True)
class DraftStatement:
    text: str
    citations: tuple[DraftCitation, ...]


@dataclass(frozen=True, slots=True)
class Draft:
    statements: tuple[DraftStatement, ...]
    insufficient: bool = False
    note: str | None = None
    input_tokens: int = 0
    output_tokens: int = 0
    cost_estimate_usd: Decimal | None = None
    notes: Mapping[str, Any] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class SynthesizerIdentity:
    provider: str
    model: str
    prompt_name: str
    prompt_version: str
    prompt_template: str = ""
    settings: Mapping[str, Any] = field(default_factory=dict)

    @property
    def prompt_hash(self) -> str:
        return hashlib.sha256(self.prompt_template.encode("utf-8")).hexdigest()

    def as_json(self) -> dict[str, Any]:
        return {
            "provider": self.provider,
            "model": self.model,
            "prompt": [self.prompt_name, self.prompt_version, self.prompt_hash],
            "settings": dict(self.settings),
        }


@dataclass(frozen=True, slots=True)
class CitationRecord:
    """One row of an answer's evidence bundle."""

    span_id: UUID
    statement_ordinal: int
    ordinal: int
    verification_status: VerificationStatus
    details: Mapping[str, Any]
