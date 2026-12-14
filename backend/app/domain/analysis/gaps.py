"""Candidate research gaps from the coverage of reported results (workflow E, requirement E2).

"No retrieved evidence" is never a gap (master plan, workflow E). This module only finds where
the extracted results of the searched papers are silent: a method that reports a metric on
some datasets but not on one where other methods report that metric. Each such cell is a
*candidate*, to be checked against the text of the papers (a result extraction missed is the
commonest reason for an empty cell) and always shown with what was searched and what was not.

Rules (``gaps-1``):

* rows are methods (result subjects, after merges), columns are datasets (the dataset
  condition of the result, stated or inferred), restricted to one metric when asked;
* a cell is a candidate when the method has no result on the dataset, the method reports the
  metric on at least one other dataset, and at least one other method reports it on this one;
* candidates are ordered by how many other methods report on the dataset, then by how many
  datasets the method reports on, and at most ``MAX_GAPS`` are kept.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.extraction.verification import name_key
from app.domain.vocabulary import MetricDirection

GAP_RULES_VERSION = "gaps-1"
MAX_GAPS = 25


@dataclass(frozen=True, slots=True)
class Observation:
    """One reported result, reduced to where it sits in the coverage matrix."""

    result_id: UUID
    paper_id: UUID
    subject_id: UUID
    subject_name: str
    setting: str  # the dataset's comparison key
    setting_label: str
    metric_id: UUID
    metric_name: str
    value_text: str
    value_numeric: Decimal | None
    direction: MetricDirection


def setting_key(name: str) -> str:
    return name_key(name)


@dataclass(frozen=True, slots=True)
class CandidateGap:
    subject_id: UUID
    subject_name: str
    setting: str
    setting_label: str
    metric_id: UUID
    metric_name: str
    # Where the method does report the metric.
    subject_settings: tuple[str, ...]
    subject_results: tuple[UUID, ...]
    # Who reports the metric on this dataset, and the best of those results.
    other_subjects: tuple[str, ...]
    setting_results: tuple[UUID, ...]
    best: Observation | None

    def as_json(self) -> dict[str, Any]:
        return {
            "subject_id": str(self.subject_id),
            "subject": self.subject_name,
            "setting": self.setting_label,
            "metric_id": str(self.metric_id),
            "metric": self.metric_name,
            "subject_settings": list(self.subject_settings),
            "subject_result_ids": [str(r) for r in self.subject_results],
            "other_subjects": list(self.other_subjects),
            "setting_result_ids": [str(r) for r in self.setting_results],
            "best": {
                "result_id": str(self.best.result_id),
                "subject": self.best.subject_name,
                "value_text": self.best.value_text,
                "direction": self.best.direction.value,
            }
            if self.best
            else None,
        }


@dataclass(frozen=True, slots=True)
class Coverage:
    subjects: int
    settings: int
    metrics: int
    results: int
    papers_with_results: int
    filled_cells: int
    candidates: tuple[CandidateGap, ...]
    truncated: bool

    def counts(self) -> dict[str, Any]:
        return {
            "subjects": self.subjects,
            "settings": self.settings,
            "metrics": self.metrics,
            "results": self.results,
            "papers_with_results": self.papers_with_results,
            "filled_cells": self.filled_cells,
            "candidates": len(self.candidates),
            "truncated": self.truncated,
        }


def _best(observations: Sequence[Observation]) -> Observation | None:
    numeric = [o for o in observations if o.value_numeric is not None]
    if not numeric:
        return None
    direction = numeric[0].direction
    if direction is MetricDirection.HIGHER_IS_BETTER:
        return max(numeric, key=lambda o: (o.value_numeric, str(o.result_id)))
    if direction is MetricDirection.LOWER_IS_BETTER:
        return min(numeric, key=lambda o: (o.value_numeric, str(o.result_id)))
    return None


def find_gaps(
    observations: Sequence[Observation],
    *,
    metric_id: UUID | None = None,
    limit: int = MAX_GAPS,
) -> Coverage:
    """The coverage of the reported results and the candidate gaps in it."""
    scoped = [o for o in observations if metric_id is None or o.metric_id == metric_id]
    by_cell: dict[tuple[UUID, str, UUID], list[Observation]] = defaultdict(list)
    subject_names: dict[UUID, str] = {}
    setting_labels: dict[str, str] = {}
    metric_names: dict[UUID, str] = {}
    for o in scoped:
        by_cell[(o.subject_id, o.setting, o.metric_id)].append(o)
        subject_names.setdefault(o.subject_id, o.subject_name)
        setting_labels.setdefault(o.setting, o.setting_label)
        metric_names.setdefault(o.metric_id, o.metric_name)

    filled = {(subject, setting) for subject, setting, _ in by_cell}
    # Where each method reports each metric, and who reports each metric on each dataset.
    reported_at: dict[UUID, dict[UUID, set[str]]] = defaultdict(lambda: defaultdict(set))
    reported_by: dict[str, dict[UUID, set[UUID]]] = defaultdict(lambda: defaultdict(set))
    for subject, setting, metric in by_cell:
        reported_at[subject][metric].add(setting)
        reported_by[setting][metric].add(subject)

    candidates: list[tuple[tuple[Any, ...], CandidateGap]] = []
    for subject in subject_names:
        for setting in setting_labels:
            if (subject, setting) in filled:
                continue
            shared = {
                metric: len(reported_by[setting][metric] - {subject})
                for metric, places in reported_at[subject].items()
                if places - {setting} and reported_by[setting][metric] - {subject}
            }
            if not shared:
                continue
            metric = min(shared, key=lambda m: (-shared[m], metric_names[m].lower(), str(m)))
            own = [
                o
                for place in sorted(reported_at[subject][metric] - {setting})
                for o in by_cell[(subject, place, metric)]
            ]
            here = [
                o
                for other in sorted(reported_by[setting][metric] - {subject}, key=str)
                for o in by_cell[(other, setting, metric)]
            ]
            others = sorted({o.subject_name for o in here})
            places = sorted({o.setting_label for o in own})
            gap = CandidateGap(
                subject_id=subject,
                subject_name=subject_names[subject],
                setting=setting,
                setting_label=setting_labels[setting],
                metric_id=metric,
                metric_name=metric_names[metric],
                subject_settings=tuple(places),
                subject_results=tuple(sorted({o.result_id for o in own}, key=str)),
                other_subjects=tuple(others),
                setting_results=tuple(sorted({o.result_id for o in here}, key=str)),
                best=_best(here),
            )
            order = (
                -len(others),
                -len(places),
                subject_names[subject].lower(),
                setting_labels[setting].lower(),
            )
            candidates.append((order, gap))
    candidates.sort(key=lambda item: item[0])
    return Coverage(
        subjects=len(subject_names),
        settings=len(setting_labels),
        metrics=len(metric_names),
        results=len(scoped),
        papers_with_results=len({o.paper_id for o in scoped}),
        filled_cells=len(filled),
        candidates=tuple(gap for _, gap in candidates[:limit]),
        truncated=len(candidates) > limit,
    )


def gap_limitations(papers_searched: int, *, metric: str | None) -> str:
    """What a gap analysis cannot see, in words shown with every candidate."""
    scope = f"for {metric} " if metric else ""
    return (
        f"Only the results extracted from the {papers_searched} indexed papers of this project "
        f"were compared {scope}and their text searched for mentions; no other literature was "
        "searched. A result that extraction missed, a paper outside the project, or work "
        "published elsewhere can fill any of these cells. A candidate is a place to look, not "
        "evidence that nobody has done the work."
    )
