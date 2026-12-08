"""A gold research question, as stored in ``evaluations/golden_questions`` (Benchmark
Specification §2.3). The fields mirror ``question.schema.json``; a file that the schema accepts
loads here, and one with an unknown field does not.
"""

from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

Category = Literal[
    "paper_lookup",
    "method_extraction",
    "dataset_protocol_analysis",
    "experimental_comparison",
    "citation_lineage",
    "multi_hop",
    "contradiction",
    "synthesis",
    "gap_analysis",
    "hypothesis",
]
SpanKindName = Literal[
    "text",
    "table_cell",
    "table_region",
    "figure",
    "figure_caption",
    "equation",
    "reference_entry",
]
TABLE_KINDS = frozenset({"table_cell", "table_region"})


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PaperVersionRef(_Model):
    corpus_paper_id: str
    version_label: str
    content_hash: str = Field(pattern=r"^sha256:[0-9a-f]{64}$")

    @property
    def sha256(self) -> str:
        return self.content_hash.removeprefix("sha256:")


class GoldSpan(_Model):
    span_id: str
    paper_version: PaperVersionRef
    page: int = Field(ge=1)
    page_end: int | None = Field(default=None, ge=1)
    span_kind: SpanKindName
    section_kind: str | None = None
    exact_text: str = Field(min_length=1)
    table_label: str | None = None
    row_header: str | None = None
    column_header: str | None = None
    bounding_boxes: list[dict[str, Any]] | None = None


class ReferenceClaim(_Model):
    claim_id: str = Field(pattern=r"^RC-[0-9]{2,}$")
    text: str = Field(min_length=5)
    importance: Literal["essential", "supplementary"]
    span_ids: list[str] = Field(min_length=1)


class Counterevidence(_Model):
    span_id: str
    effect: Literal["contradicts", "qualifies", "limits_scope"]
    note: str


class ExpectedPapers(_Model):
    required: list[PaperVersionRef]
    acceptable: list[PaperVersionRef]


class NegativeAnswer(_Model):
    is_negative: bool
    kind: Literal["not_found_in_corpus", "not_comparable", "insufficient_evidence"] | None = None
    explanation: str | None = None


class GoldQuestion(_Model):
    question_id: str = Field(pattern=r"^GQ-[0-9]{4}$")
    benchmark_version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    split: Literal["dev", "test", "retired"]
    question: str = Field(min_length=10)
    category: Category
    difficulty_tags: list[str] = Field(min_length=1)
    expected_papers: ExpectedPapers
    gold_spans: list[GoldSpan]
    reference_claims: list[ReferenceClaim]
    counterevidence: list[Counterevidence]
    negative_answer: NegativeAnswer
    rubric: list[dict[str, Any]] = Field(min_length=1)
    provenance: dict[str, Any]
    condition_notes: list[dict[str, Any]] | None = None
    expected_relationships: list[dict[str, Any]] | None = None
    ambiguity_notes: str | None = None
    acceptable_alternatives: list[str] | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        known = {span.span_id for span in self.gold_spans}
        if len(known) != len(self.gold_spans):
            raise ValueError("gold span identifiers must be unique within a question")
        cited = {span_id for claim in self.reference_claims for span_id in claim.span_ids}
        cited |= {item.span_id for item in self.counterevidence}
        if cited - known:
            raise ValueError(f"unknown gold span referenced: {sorted(cited - known)}")
        if not self.negative_answer.is_negative and not (self.gold_spans and self.reference_claims):
            raise ValueError("an answerable question needs gold spans and reference claims")
        if self.negative_answer.is_negative and not (
            self.negative_answer.kind and self.negative_answer.explanation
        ):
            raise ValueError("a negative answer needs its kind and an explanation")
        return self

    @property
    def scored_for_retrieval(self) -> bool:
        """Questions without gold spans are scored by answer correctness only (Metric
        Definitions §6)."""
        return bool(self.gold_spans)

    @property
    def counterevidence_ids(self) -> frozenset[str]:
        return frozenset(item.span_id for item in self.counterevidence)

    def relevance(self, span_id: str) -> int:
        """Graded relevance of a gold span: 2 when an essential reference claim rests on it,
        1 otherwise (supplementary claims, counter-evidence, acceptable papers)."""
        essential = any(
            claim.importance == "essential" and span_id in claim.span_ids
            for claim in self.reference_claims
        )
        return 2 if essential else 1
