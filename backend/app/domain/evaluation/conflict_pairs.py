"""A gold contradiction pair, as stored in ``evaluations/contradiction_pairs`` (Benchmark
Specification §2, set C4; Annotation Guideline §7.2). The fields mirror ``pair.schema.json``;
a file that the schema accepts loads here, and one with an unknown field does not.

A side is named the way an annotator reads it in the paper: the paper version by its content
hash, the page and the exact text. A result side also names its metric and value (and, when
the paper reports the same metric more than once, the method or dataset), so that it can be
found among the extracted results without trusting extracted offsets.
"""

from decimal import Decimal
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.domain.evaluation.questions import PaperVersionRef
from app.domain.vocabulary import ConflictType


class _Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GoldSide(_Model):
    side_type: Literal["result", "claim"]
    paper_version: PaperVersionRef
    page: int = Field(ge=1)
    exact_text: str = Field(min_length=1)
    # A result side only.
    metric: str | None = Field(default=None, min_length=1)
    value: str | None = Field(default=None, pattern=r"^-?[0-9]+(\.[0-9]+)?$")
    subject: str | None = Field(default=None, min_length=1)
    dataset: str | None = Field(default=None, min_length=1)

    @model_validator(mode="after")
    def _complete(self) -> Self:
        result_fields = (self.metric, self.value, self.subject, self.dataset)
        if self.side_type == "result":
            if not (self.metric and self.value):
                raise ValueError("a result side names its metric and value")
        elif any(field is not None for field in result_fields):
            raise ValueError("a claim side has no metric, value, subject or dataset")
        return self

    @property
    def numeric(self) -> Decimal | None:
        return Decimal(self.value) if self.value is not None else None


class GoldCondition(_Model):
    key: str = Field(pattern=r"^[a-z][a-z0-9_]*$")
    a: str | None = None
    b: str | None = None


class GoldExplanation(_Model):
    text: str = Field(min_length=5)
    kind: str | None = None
    span_ids: list[str] = Field(default_factory=list)


class GoldConflictPair(_Model):
    pair_id: str = Field(pattern=r"^CP-[0-9]{4}$")
    benchmark_version: str = Field(pattern=r"^[0-9]+\.[0-9]+\.[0-9]+$")
    split: Literal["dev", "test", "retired"]
    side_a: GoldSide
    side_b: GoldSide
    conflict_type: ConflictType
    matching_conditions: list[GoldCondition]
    differing_conditions: list[GoldCondition]
    unknown_conditions: list[GoldCondition]
    alternative_explanations: list[GoldExplanation]
    provenance: dict[str, Any]
    notes: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        if self.side_a == self.side_b:
            raise ValueError("the two sides of a pair must differ")
        absent = [key for key in ("annotator", "guideline_version") if not self.provenance.get(key)]
        if absent:
            raise ValueError(f"provenance needs {absent}")
        keys = [
            condition.key
            for rows in (
                self.matching_conditions,
                self.differing_conditions,
                self.unknown_conditions,
            )
            for condition in rows
        ]
        repeated = sorted({key for key in keys if keys.count(key) > 1})
        if repeated:
            raise ValueError(f"a condition key is listed more than once: {repeated}")
        incomplete = [c.key for c in self.differing_conditions if not (c.a and c.b)]
        if incomplete:
            raise ValueError(f"a differing condition needs both values: {incomplete}")
        return self

    @property
    def kind(self) -> str:
        """``result-result``, ``claim-claim`` or ``claim-result``: the slice a pair reports in."""
        return "-".join(sorted((self.side_a.side_type, self.side_b.side_type)))

    @property
    def is_conflict(self) -> bool:
        return self.conflict_type is not ConflictType.NO_CONFLICT

    @property
    def differing_keys(self) -> frozenset[str]:
        return frozenset(condition.key for condition in self.differing_conditions)
