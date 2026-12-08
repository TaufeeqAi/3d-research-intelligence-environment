"""Stored records produced by extraction (ontology §3.4 to §3.7).

Field names match the column names of their tables, so the persistence adapter maps them
without per-model code.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from app.domain.vocabulary import (
    AliasKind,
    ConditionValueSource,
    EntityStatus,
    EntityType,
    EvidenceRole,
    MetricDirection,
    Origin,
    QuestionKind,
    ReviewStatus,
    RunStatus,
    ValueOrigin,
    VerificationStatus,
    VerifierKind,
)


@dataclass(frozen=True, slots=True)
class ExtractionRun:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    parse_run_id: UUID
    provider: str
    model_name: str
    model_version: str | None
    prompt_name: str
    prompt_version: str
    schema_name: str
    schema_version: str
    config_hash: str
    status: RunStatus
    token_usage: Mapping[str, Any] | None
    cost_estimate_usd: Decimal | None
    error: Mapping[str, Any] | None
    report: Mapping[str, Any] | None
    output_storage_key: str | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class ResearchQuestion:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    question_text: str
    question_kind: QuestionKind
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    superseded_by_id: UUID | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class EvidenceLink:
    """A link from an item to an evidence span. ``owner_id`` is the item's id; the table that
    stores the link (claim, research question, experiment or result evidence) names it."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    owner_id: UUID
    evidence_span_id: UUID
    evidence_role: EvidenceRole
    verification_status: VerificationStatus
    verification_details: Mapping[str, Any]
    verifier_kind: VerifierKind | None
    verifier_id: str | None
    verifier_version: str | None
    verifier_score: Decimal | None
    checked_at: datetime | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class ConditionSet:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID | None
    label: str | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class Condition:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    condition_set_id: UUID
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource
    evidence_span_id: UUID | None
    inference_basis: str | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class Experiment:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    label: str
    description: str | None
    condition_set_id: UUID | None
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    superseded_by_id: UUID | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class Result:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    experiment_id: UUID
    paper_version_id: UUID
    subject_entity_id: UUID | None
    metric_entity_id: UUID
    value_text: str
    value_numeric: Decimal | None
    unit: str | None
    direction: MetricDirection
    value_origin: ValueOrigin
    condition_overrides_id: UUID | None
    value_matches_evidence: bool | None
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    superseded_by_id: UUID | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class Entity:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    entity_type: EntityType
    canonical_name: str
    description: str | None
    status: EntityStatus
    merged_into_id: UUID | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1


@dataclass(frozen=True, slots=True)
class EntityAlias:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    entity_id: UUID
    alias_text: str
    alias_kind: AliasKind
    evidence_span_id: UUID | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class EntityMentionRecord:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    entity_id: UUID
    evidence_span_id: UUID
    surface_text: str
    resolution_score: Decimal | None
    extraction_run_id: UUID | None
    created_at: datetime
    created_by: UUID | None
