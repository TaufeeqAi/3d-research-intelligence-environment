"""How much a workspace holds, at a glance: the figures of its overview page."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from app.domain.vocabulary import (
    ConflictStatus,
    HypothesisStatus,
    IngestionState,
    ReviewStatus,
)


@dataclass(frozen=True, slots=True)
class WorkspaceOverview:
    """Counts of a workspace's records. Each mapping holds only the statuses that occur.

    Ingestion counts the latest job of each paper version, so a retried upload counts once.
    Claims, results and relationships count current records (not ones superseded by a later
    extraction); conflicts count current assessments (not ones a revision replaced).
    """

    papers: int
    paper_versions: int
    projects: int
    entities: int
    ingestion: Mapping[IngestionState, int] = field(default_factory=dict)
    claims: Mapping[ReviewStatus, int] = field(default_factory=dict)
    results: Mapping[ReviewStatus, int] = field(default_factory=dict)
    relationships: Mapping[ReviewStatus, int] = field(default_factory=dict)
    conflicts: Mapping[ConflictStatus, int] = field(default_factory=dict)
    hypotheses: Mapping[HypothesisStatus, int] = field(default_factory=dict)
