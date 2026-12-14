"""Execution records of retrieval, research and evaluation, and projection versions
(ontology §3.9). A run is written while it executes and is immutable once it has finished."""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.common.ids import new_id
from app.domain.vocabulary import ProjectionStatus, ResearchWorkflow, RunStatus

CHUNK_INDEX_PROJECTION = "chunk_index"


@dataclass(frozen=True, slots=True)
class RunRecord:
    """A retrieval run or a research run of a project."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID
    status: RunStatus
    configuration: Mapping[str, Any]
    inputs: Mapping[str, Any]
    outputs: Mapping[str, Any] | None
    versions: Mapping[str, Any]
    error: Mapping[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    created_by: UUID | None
    # What a research run did; retrieval runs have no workflow.
    workflow: ResearchWorkflow = ResearchWorkflow.ANSWER

    @classmethod
    def start(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        project_id: UUID,
        configuration: Mapping[str, Any],
        inputs: Mapping[str, Any],
        versions: Mapping[str, Any],
        now: datetime,
        created_by: UUID | None,
        workflow: ResearchWorkflow = ResearchWorkflow.ANSWER,
    ) -> RunRecord:
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            status=RunStatus.RUNNING,
            configuration=configuration,
            inputs=inputs,
            outputs=None,
            versions=versions,
            error=None,
            started_at=now,
            finished_at=None,
            created_at=now,
            created_by=created_by,
            workflow=workflow,
        )

    def succeeded(self, outputs: Mapping[str, Any], now: datetime) -> RunRecord:
        return replace(self, status=RunStatus.SUCCEEDED, outputs=outputs, finished_at=now)

    def failed(self, error: Mapping[str, Any], now: datetime) -> RunRecord:
        return replace(self, status=RunStatus.FAILED, error=error, finished_at=now)


@dataclass(frozen=True, slots=True)
class EvaluationRun:
    id: UUID
    tenant_id: UUID
    suite: str
    status: RunStatus
    configuration: Mapping[str, Any]
    inputs: Mapping[str, Any]
    outputs: Mapping[str, Any] | None
    versions: Mapping[str, Any]
    error: Mapping[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    created_by: UUID | None


@dataclass(frozen=True, slots=True)
class ProjectionVersion:
    """One build of a derived store for a workspace (ontology §8)."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    projection_name: str
    version: int
    status: ProjectionStatus
    built_at: datetime | None
    details: Mapping[str, Any]
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1
