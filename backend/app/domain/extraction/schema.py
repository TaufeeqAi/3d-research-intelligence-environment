"""The structured output every extractor returns (schema ``paper-extraction``).

The schema is the contract between an extractor (a model or the built-in rules) and the rest of
the pipeline. An extractor proposes; nothing it says is trusted. Every item carries exact
quotations, and an item becomes evidence only after its quotations are found in the parsed
document by code (verification layer V1).

Changing a field's meaning requires a new ``SCHEMA_VERSION``: earlier extraction runs keep the
version they were produced with, so their output can still be read.
"""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

SCHEMA_NAME = "paper-extraction"
SCHEMA_VERSION = "1.0"

EntityKind = Literal["method", "model", "dataset", "metric", "task", "benchmark", "software"]
ClaimKind = Literal[
    "contribution",
    "empirical_finding",
    "comparative_finding",
    "method_property",
    "negative_result",
    "limitation",
    "assumption",
    "background",
    "future_work",
]
Stance = Literal["author_reported", "author_interpreted", "measured"]
Direction = Literal["higher_is_better", "lower_is_better", "not_applicable"]
ValueOriginKind = Literal[
    "own_measurement", "copied_from_cited_work", "reproduced_by_authors", "unclear"
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Quote(_Strict):
    """An exact, contiguous quotation from the paper, copied character for character."""

    text: str = Field(description="Exact text copied from the paper, one sentence or less.")
    page: int | None = Field(default=None, description="1-based page number where it appears.")


class ExtractedCondition(_Strict):
    key: str = Field(
        description="Snake-case key, e.g. dataset, split, metric_implementation, resolution, "
        "frames_conditioned, frames_predicted. Use custom:<key> for anything else."
    )
    value: str
    quote: Quote | None = Field(default=None, description="Where the paper states this value.")


class EntityMention(_Strict):
    name: str
    entity_type: EntityKind


class ExtractedQuestion(_Strict):
    text: str = Field(description="The question or objective, as a self-contained sentence.")
    kind: Literal["primary", "secondary"] = "primary"
    quotes: list[Quote] = Field(description="Sentences that state the question.")


class ExtractedClaim(_Strict):
    claim_type: ClaimKind
    proposition: str = Field(
        description="A self-contained sentence that can be read without the paper."
    )
    epistemic_status: Stance
    qualifiers: list[str] = Field(
        default_factory=list, description="Hedges used by the source, verbatim."
    )
    quotes: list[Quote] = Field(description="Sentences that support the proposition.")
    conditions: list[ExtractedCondition] = Field(default_factory=list)
    entities: list[EntityMention] = Field(default_factory=list)


class ExtractedEntity(_Strict):
    name: str = Field(description="The name as the paper writes it.")
    entity_type: EntityKind
    aliases: list[str] = Field(default_factory=list)
    introduced_by_paper: bool = False
    quote: Quote | None = Field(default=None, description="A sentence that mentions it.")


class TableReference(_Strict):
    table_label: str = Field(description="As printed, e.g. 'Table 2'.")
    row_label: str = Field(description="Text of the row's first cell.")
    column_label: str = Field(description="Text of the column header.")


class ExtractedResult(_Strict):
    experiment: str = Field(description="Short label for the experiment this belongs to.")
    method: str | None = Field(default=None, description="The system or model measured.")
    metric: str
    dataset: str | None = None
    split: str | None = None
    value_text: str = Field(description="The value exactly as printed, e.g. '94.1' or '12.3±0.4'.")
    unit: str | None = None
    direction: Direction = "not_applicable"
    value_origin: ValueOriginKind = "unclear"
    table: TableReference | None = None
    quote: Quote | None = Field(
        default=None, description="Sentence stating the value, when it is not in a table."
    )


class PaperExtraction(_Strict):
    """Everything proposed from one paper version by one extraction run."""

    title: str | None = None
    research_questions: list[ExtractedQuestion] = Field(default_factory=list)
    claims: list[ExtractedClaim] = Field(default_factory=list)
    entities: list[ExtractedEntity] = Field(default_factory=list)
    results: list[ExtractedResult] = Field(default_factory=list)

    @property
    def item_count(self) -> int:
        return (
            len(self.research_questions) + len(self.claims) + len(self.entities)
            + len(self.results)
        )  # fmt: skip
