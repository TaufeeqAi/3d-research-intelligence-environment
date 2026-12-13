"""The community index: builds, communities, their members and reports (ADR-013).

The index is derived from the graph projection, which is itself derived from canonical
records (ADR-008). Like the projection it can be dropped and built again. Unlike it, a build
may call a model to write reports, so every build records the configuration, the versions and
the cost that produced it, and a build whose inputs did not change is skipped.

A report is a guide to a community, never evidence. Retrieval uses reports only to choose
communities; what it returns are the evidence spans of the relationships and citations inside
them, and an answer cites those spans, never a report.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime
from enum import StrEnum
from typing import Any
from uuid import UUID

from app.domain.common.errors import InvalidInputError
from app.domain.common.ids import new_id
from app.domain.vocabulary import IndexBuildStatus, ReportKind

# The audit action and outbox event that asks the worker to build the index.
BUILD_REQUESTED = "graphrag_index.requested"
ADAPTER_VERSION = "graphrag-adapter-1"
ALGORITHM_VERSION = "louvain-1"
EXTRACTIVE_REPORTER = "extractive-1"
# Builds whose communities are kept: the current one and the one before it.
KEPT_BUILDS = 2

MAX_LEVELS = 6
MAX_FINDINGS = 12
MAX_TITLE = 200
MAX_SUMMARY = 2000
MAX_FINDING = 600


class ReviewPolicy(StrEnum):
    """Which relationships between papers and entities a build may use."""

    # Only machine- or human-verified relationships (ADR-013): the default.
    ACCEPTED = "accepted"
    # Also proposed ones, never rejected or disputed ones.
    NOT_REJECTED = "not_rejected"


@dataclass(frozen=True, slots=True)
class IndexConfiguration:
    review_policy: ReviewPolicy = ReviewPolicy.ACCEPTED
    # A citation between two papers of the workspace, read from a reference list.
    include_citations: bool = True
    # Entity mentions, as weak ties between a paper and the entities it names.
    include_mentions: bool = True
    resolution: float = 1.0
    max_levels: int = 4
    min_community_size: int = 2
    max_findings: int = 8

    def __post_init__(self) -> None:
        if not 0.1 <= self.resolution <= 10:
            raise InvalidInputError("resolution must be between 0.1 and 10")
        if not 1 <= self.max_levels <= MAX_LEVELS:
            raise InvalidInputError(f"max_levels must be between 1 and {MAX_LEVELS}")
        if not 2 <= self.min_community_size <= 100:
            raise InvalidInputError("min_community_size must be between 2 and 100")
        if not 1 <= self.max_findings <= MAX_FINDINGS:
            raise InvalidInputError(f"max_findings must be between 1 and {MAX_FINDINGS}")

    def as_json(self) -> dict[str, Any]:
        return {
            "review_policy": self.review_policy.value,
            "include_citations": self.include_citations,
            "include_mentions": self.include_mentions,
            "resolution": self.resolution,
            "max_levels": self.max_levels,
            "min_community_size": self.min_community_size,
            "max_findings": self.max_findings,
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> IndexConfiguration:
        defaults = cls()
        return cls(
            review_policy=ReviewPolicy(data.get("review_policy", defaults.review_policy)),
            include_citations=bool(data.get("include_citations", defaults.include_citations)),
            include_mentions=bool(data.get("include_mentions", defaults.include_mentions)),
            resolution=float(data.get("resolution", defaults.resolution)),
            max_levels=int(data.get("max_levels", defaults.max_levels)),
            min_community_size=int(data.get("min_community_size", defaults.min_community_size)),
            max_findings=int(data.get("max_findings", defaults.max_findings)),
        )


class NodeType(StrEnum):
    PAPER = "paper"
    ENTITY = "entity"


@dataclass(frozen=True, slots=True, order=True)
class NodeKey:
    """A node of the community graph: a paper or an entity, by its canonical identifier."""

    node_type: NodeType
    canonical_id: UUID

    def __str__(self) -> str:
        return f"{self.node_type.value}:{self.canonical_id}"


def _ids(values: Sequence[Any] | None) -> tuple[UUID, ...]:
    return tuple(UUID(str(value)) for value in values or ())


@dataclass(frozen=True, slots=True)
class Finding:
    """One statement of a report, with the records and evidence spans it rests on."""

    text: str
    relationship_ids: tuple[UUID, ...] = ()
    citation_ids: tuple[UUID, ...] = ()
    evidence_span_ids: tuple[UUID, ...] = ()
    paper_ids: tuple[UUID, ...] = ()

    def as_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "relationship_ids": [str(value) for value in self.relationship_ids],
            "citation_ids": [str(value) for value in self.citation_ids],
            "evidence_span_ids": [str(value) for value in self.evidence_span_ids],
            "paper_ids": [str(value) for value in self.paper_ids],
        }

    @classmethod
    def from_json(cls, data: Mapping[str, Any]) -> Finding:
        return cls(
            text=str(data.get("text", "")),
            relationship_ids=_ids(data.get("relationship_ids")),
            citation_ids=_ids(data.get("citation_ids")),
            evidence_span_ids=_ids(data.get("evidence_span_ids")),
            paper_ids=_ids(data.get("paper_ids")),
        )


@dataclass(frozen=True, slots=True)
class CommunityReport:
    title: str
    summary: str
    findings: tuple[Finding, ...]
    kind: ReportKind

    def __post_init__(self) -> None:
        object.__setattr__(self, "title", _clip(self.title, MAX_TITLE) or "(untitled)")
        object.__setattr__(self, "summary", _clip(self.summary, MAX_SUMMARY))
        object.__setattr__(
            self,
            "findings",
            tuple(
                replace(finding, text=_clip(finding.text, MAX_FINDING))
                for finding in self.findings[:MAX_FINDINGS]
                if finding.text.strip()
            ),
        )


def _clip(text: str, limit: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "\N{HORIZONTAL ELLIPSIS}"


# ------------------------------------------------------------------- stored records
@dataclass(frozen=True, slots=True)
class GraphRagIndex:
    """One build of a workspace's community index (table ``graphrag_indexes``)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    version: int
    status: IndexBuildStatus
    projection_version_id: UUID | None
    configuration: Mapping[str, Any]
    versions: Mapping[str, Any]
    input_fingerprint: str | None
    counts: Mapping[str, Any]
    usage: Mapping[str, Any]
    error: Mapping[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None
    # Set when the graph changed after the build; the build is still served until replaced.
    stale_since: datetime | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1

    @classmethod
    def request(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        version: int,
        configuration: IndexConfiguration,
        versions: Mapping[str, Any],
        now: datetime,
        created_by: UUID | None,
    ) -> GraphRagIndex:
        return cls(
            id=new_id(), tenant_id=tenant_id, workspace_id=workspace_id, version=version,
            status=IndexBuildStatus.REQUESTED, projection_version_id=None,
            configuration=configuration.as_json(), versions=dict(versions),
            input_fingerprint=None, counts={}, usage={}, error=None, started_at=None,
            finished_at=None, stale_since=None, created_at=now, created_by=created_by,
        )  # fmt: skip

    @property
    def settings(self) -> IndexConfiguration:
        return IndexConfiguration.from_json(self.configuration)

    def started(self, projection_version_id: UUID, now: datetime) -> GraphRagIndex:
        return replace(
            self,
            status=IndexBuildStatus.BUILDING,
            projection_version_id=projection_version_id,
            started_at=now,
        )

    def finished(
        self,
        status: IndexBuildStatus,
        *,
        fingerprint: str,
        counts: Mapping[str, Any],
        usage: Mapping[str, Any],
        now: datetime,
    ) -> GraphRagIndex:
        return replace(
            self,
            status=status,
            input_fingerprint=fingerprint,
            counts=dict(counts),
            usage=dict(usage),
            finished_at=now,
        )

    def failed(self, error: Mapping[str, Any], now: datetime) -> GraphRagIndex:
        return replace(self, status=IndexBuildStatus.FAILED, error=dict(error), finished_at=now)


@dataclass(frozen=True, slots=True)
class Community:
    """A group of papers and entities at one level of the hierarchy, with its report.

    Level 0 holds the broadest communities; each community of level n + 1 lies inside one
    community of level n, its parent.
    """

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    index_id: UUID
    level: int
    parent_id: UUID | None
    # Position within its level, largest internal weight first.
    ordinal: int
    title: str
    summary: str
    findings: tuple[Finding, ...]
    report_kind: ReportKind
    paper_count: int
    entity_count: int
    weight: float
    created_at: datetime
    created_by: UUID | None = None

    @property
    def report(self) -> CommunityReport:
        return CommunityReport(self.title, self.summary, self.findings, self.report_kind)

    @property
    def paper_ids(self) -> frozenset[UUID]:
        return frozenset(paper for finding in self.findings for paper in finding.paper_ids)


@dataclass(frozen=True, slots=True)
class CommunityMember:
    tenant_id: UUID
    workspace_id: UUID
    index_id: UUID
    community_id: UUID
    node_type: NodeType
    canonical_id: UUID
    label: str
    # The member's total link weight inside its community.
    weight: float
    entity_type: str | None = None
    id: UUID = field(default_factory=new_id)

    @property
    def key(self) -> NodeKey:
        return NodeKey(self.node_type, self.canonical_id)
