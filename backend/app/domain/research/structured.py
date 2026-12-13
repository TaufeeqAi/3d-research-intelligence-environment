"""Reported results as a retrieval path, and the conditions an answer's numbers carry (C3).

A question that names a metric, or asks for a comparison, is about results the papers report.
Text retrieval finds passages that look like such a question; the result records say which
number was reported, for which method, under which conditions, and whether two numbers can be
set side by side. This module chooses the rows a question is about and compares them. The
comparability level comes from the comparability rules (Domain Specification §6), computed by
code; nothing here is decided by a model.

A statement of the answer is linked to a row when it states the row's value and cites the
passage that holds the row's evidence. The reader then sees the number with its conditions
and its comparability, not the number alone.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.analysis.comparability import Comparability, ReportedResult, compare
from app.domain.common.numbers import extract_numbers
from app.domain.extraction.verification import name_key
from app.domain.vocabulary import ConditionValueSource, MetricDirection, ReviewStatus

STRUCTURED_VERSION = "structured-1"
MAX_METRICS = 2
MAX_ROWS = 20
# Condition keys that name what a result was measured on.
SETTING_KEYS = ("dataset", "task", "environment_suite", "benchmark")


@dataclass(frozen=True, slots=True)
class ConditionValue:
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource

    def as_json(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "value_text": self.value_text,
            "unit": self.unit,
            "value_source": self.value_source.value,
        }


@dataclass(frozen=True, slots=True)
class ResultRow:
    """One reported result of the latest version of a paper in scope."""

    result_id: UUID
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    metric_id: UUID
    metric_name: str
    subject_id: UUID | None
    subject_name: str | None
    value_text: str
    value_numeric: Decimal | None
    unit: str | None
    direction: MetricDirection
    review_status: ReviewStatus
    conditions: tuple[ConditionValue, ...]
    evidence_span_ids: tuple[UUID, ...]
    reported: ReportedResult
    # The retrieval chunks that hold the row's evidence spans.
    chunk_ids: frozenset[UUID] = frozenset()
    comparability: Comparability | None = None

    def condition(self, key: str) -> ConditionValue | None:
        return next((c for c in self.conditions if c.key == key), None)

    def as_json(self, *, reference: bool) -> dict[str, Any]:
        return {
            "result_id": str(self.result_id),
            "paper_id": str(self.paper_id),
            "paper_title": self.paper_title,
            "paper_version_id": str(self.paper_version_id),
            "version_label": self.version_label,
            "subject": self.subject_name,
            "value_text": self.value_text,
            "value_numeric": str(self.value_numeric) if self.value_numeric is not None else None,
            "unit": self.unit,
            "direction": self.direction.value,
            "value_origin": self.reported.value_origin.value,
            "review_status": self.review_status.value,
            "conditions_accepted": self.reported.conditions_accepted,
            "conditions": [condition.as_json() for condition in self.conditions],
            "evidence_span_ids": [str(span) for span in self.evidence_span_ids],
            "reference": reference,
            "comparability": self.comparability.as_json() if self.comparability else None,
        }


@dataclass(frozen=True, slots=True)
class NamedSetting:
    """A dataset, benchmark or task the question names, with every name it goes by."""

    name: str
    aliases: tuple[str, ...] = ()

    @property
    def keys(self) -> frozenset[str]:
        return frozenset(name_key(value) for value in (self.name, *self.aliases) if value)


@dataclass(frozen=True, slots=True)
class Comparison:
    """The rows of one metric, best first, each compared with the best one."""

    metric_id: UUID
    metric_name: str
    direction: MetricDirection
    rows: tuple[ResultRow, ...]
    reference_result_id: UUID | None
    truncated: bool = False

    def as_json(self) -> dict[str, Any]:
        return {
            "metric_id": str(self.metric_id),
            "metric_name": self.metric_name,
            "direction": self.direction.value,
            "reference_result_id": str(self.reference_result_id)
            if self.reference_result_id
            else None,
            "rows": [
                row.as_json(reference=row.result_id == self.reference_result_id)
                for row in self.rows
            ],
            "truncated": self.truncated,
        }


@dataclass(frozen=True, slots=True)
class Selection:
    comparisons: tuple[Comparison, ...] = ()
    # Why rows were or were not chosen, for the run record.
    notes: Mapping[str, Any] = field(default_factory=dict)

    @property
    def rows(self) -> tuple[ResultRow, ...]:
        return tuple(row for comparison in self.comparisons for row in comparison.rows)

    def with_chunks(self, chunks: Mapping[UUID, UUID]) -> Selection:
        """The same rows, each knowing the chunks that hold its evidence spans."""
        return replace(
            self,
            comparisons=tuple(
                replace(
                    comparison,
                    rows=tuple(
                        replace(
                            row,
                            chunk_ids=frozenset(
                                chunks[span] for span in row.evidence_span_ids if span in chunks
                            ),
                        )
                        for row in comparison.rows
                    ),
                )
                for comparison in self.comparisons
            ),
        )

    def as_json(self) -> dict[str, Any]:
        return {
            "version": STRUCTURED_VERSION,
            "comparisons": [comparison.as_json() for comparison in self.comparisons],
            **self.notes,
        }


def _best_first(row: ResultRow) -> tuple[int, Decimal, str, str]:
    if row.value_numeric is None:
        return (1, Decimal(0), row.paper_title.lower(), str(row.result_id))
    value = (
        -row.value_numeric
        if row.direction is MetricDirection.HIGHER_IS_BETTER
        else (row.value_numeric)
    )
    return (0, value, row.paper_title.lower(), str(row.result_id))


def _measured_on(row: ResultRow, settings: Sequence[NamedSetting]) -> bool:
    wanted = {key for setting in settings for key in setting.keys}
    for key in SETTING_KEYS:
        condition = row.condition(key)
        if condition is not None and name_key(condition.value_text or "") in wanted:
            return True
    return False


def select(
    rows: Sequence[ResultRow],
    *,
    metric_ids: Sequence[UUID] = (),
    settings: Sequence[NamedSetting] = (),
    subject_ids: Collection[UUID] = (),
    paper_ids: Collection[UUID] = (),
) -> Selection:
    """The rows a question is about, grouped by metric and compared with the best row.

    Rows are narrowed to the papers the question names (if any), then to the metrics it names.
    Without a named metric, the metric most reported for the named datasets, tasks or methods
    is used; a question that names none of these selects nothing. Named datasets and tasks
    narrow the rows further when the results record them.
    """
    candidates = [row for row in rows if not paper_ids or row.paper_id in paper_ids]
    notes: dict[str, Any] = {"candidates": len(candidates)}
    if settings:
        measured = [row for row in candidates if _measured_on(row, settings)]
        if measured:
            candidates = measured
        else:
            notes["settings_not_recorded"] = [setting.name for setting in settings]
    if subject_ids:
        about = [row for row in candidates if row.subject_id in subject_ids]
        if about and not metric_ids:
            candidates = about
    if metric_ids:
        metrics = [m for m in dict.fromkeys(metric_ids) if any(r.metric_id == m for r in rows)]
        if not metrics:
            notes["skipped"] = "named_metric_not_reported"
            return Selection((), notes)
    elif settings or subject_ids:
        counts = Counter(row.metric_id for row in candidates)
        metrics = [metric for metric, _ in counts.most_common(1)]
    else:
        notes["skipped"] = "no_metric_or_setting_named"
        return Selection((), notes)

    comparisons: list[Comparison] = []
    for metric in metrics[:MAX_METRICS]:
        of_metric = sorted((r for r in candidates if r.metric_id == metric), key=_best_first)
        if not of_metric:
            continue
        shown = of_metric[:MAX_ROWS]
        reference = next((row for row in shown if row.value_numeric is not None), None)
        compared = tuple(
            row
            if reference is None or row.result_id == reference.result_id
            else replace(row, comparability=compare(reference.reported, row.reported))
            for row in shown
        )
        comparisons.append(
            Comparison(
                metric_id=metric,
                metric_name=shown[0].metric_name,
                direction=shown[0].direction,
                rows=compared,
                reference_result_id=reference.result_id if reference else None,
                truncated=len(of_metric) > len(shown),
            )
        )
    if not comparisons:
        notes["skipped"] = "no_rows_in_scope"
    return Selection(tuple(comparisons), notes)


def results_stated(
    text: str, cited_chunks: Collection[UUID], rows: Sequence[ResultRow]
) -> tuple[UUID, ...]:
    """Rows whose value the statement states and whose evidence it cites.

    Both are needed: the same number may be reported by two papers, and a statement may cite a
    table without stating any of its numbers.
    """
    stated = extract_numbers(text)
    if not stated:
        return ()
    found: list[UUID] = []
    for row in rows:
        if not row.chunk_ids & set(cited_chunks):
            continue
        values = extract_numbers(row.value_text)
        if any(number.matches(value) for number in stated for value in values):
            found.append(row.result_id)
    return tuple(dict.fromkeys(found))
