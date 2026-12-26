"""Ingestion jobs and their state machine (ontology §5.3).

A job carries one uploaded file through the stages of workflow A. Each stage commits on its own,
so a failure leaves the job at the stage that failed, and retrying resumes there instead of
starting again. What earlier stages produced is recorded in :attr:`IngestionJob.stage_outputs`.
"""

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID

from app.domain.common.characters import printable_text
from app.domain.common.errors import DomainError, InvalidTransitionError
from app.domain.common.ids import new_id
from app.domain.vocabulary import FailureClass, IngestionState

S = IngestionState

# The working stages, in order.
STAGES: tuple[IngestionState, ...] = (
    S.UPLOADED,
    S.VALIDATING,
    S.PARSING,
    S.EXTRACTING,
    S.VERIFYING,
    S.PERSISTING,
    S.INDEXING,
)
ACTIVE_STATES = frozenset(STAGES)
WAITING_STATES = frozenset({S.RETRY_PENDING, S.NEEDS_REVIEW})
TERMINAL_STATES = frozenset({S.COMPLETED, S.FAILED, S.CANCELLED})
_INTERRUPTIONS = frozenset({S.FAILED, S.NEEDS_REVIEW, S.RETRY_PENDING, S.CANCELLED})


# Marks, among the outputs of a job, the stage that a worker is working on. The mark is written
# with the move into the stage and goes away with the move out of it, so a job that is claimed
# with the mark still on it had a worker that did not live to report. A worker that lives and could
# not reach the database takes the mark away when it gives its jobs back (release_worker_leases).
_IN_PROGRESS = "in_progress"


def _at_rest(outputs: Mapping[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in outputs.items() if key != _IN_PROGRESS}


def _started(outputs: Mapping[str, Any], stage: IngestionState) -> dict[str, Any]:
    if stage not in ACTIVE_STATES:
        return _at_rest(outputs)
    return {**outputs, _IN_PROGRESS: stage.value}


def next_stage(state: IngestionState) -> IngestionState:
    if state is S.INDEXING:
        return S.COMPLETED
    return STAGES[STAGES.index(state) + 1]


def allowed_targets(state: IngestionState) -> frozenset[IngestionState]:
    """Ontology §5.3, plus a manual retry of a failed job (which resumes at its failed stage)."""
    if state in ACTIVE_STATES:
        return frozenset({next_stage(state)}) | _INTERRUPTIONS
    if state is S.RETRY_PENDING:
        return frozenset(STAGES[1:]) | {S.FAILED, S.CANCELLED}
    if state is S.NEEDS_REVIEW:
        return frozenset({S.PERSISTING, S.CANCELLED})
    if state is S.FAILED:
        return frozenset({S.RETRY_PENDING})
    return frozenset()


# Failures worth retrying automatically. Invalid input and schema violations will not change on
# a second attempt with the same input, so they go straight to FAILED (ADR-018).
_RETRYABLE = frozenset(
    {FailureClass.PROVIDER_ERROR, FailureClass.TIMEOUT, FailureClass.INTERNAL_ERROR}
)


def is_retryable(failure: FailureClass) -> bool:
    return failure in _RETRYABLE


def backoff(attempt: int, *, base_seconds: float = 30.0, cap_seconds: float = 1800.0) -> timedelta:
    """Exponential backoff: 30 s, 60 s, 120 s, ... capped at 30 minutes."""
    return timedelta(seconds=min(base_seconds * 2 ** max(attempt - 1, 0), cap_seconds))


class IngestionFailure(DomainError):  # noqa: N818 - named after the ontology term
    """A stage failed. Carries the failure class that decides whether it is retried.

    ``final`` says that trying again by itself cannot help, whatever the class.
    """

    code = "ingestion_failed"

    def __init__(
        self, failure_class: FailureClass, message: str, *, final: bool = False, **details: Any
    ) -> None:
        super().__init__(message)
        self.failure_class = failure_class
        self.final = final
        self.details = details


class NeedsReview(DomainError):  # noqa: N818 - an outcome, not an error
    """A stage produced output that a person must look at before it is persisted."""

    code = "needs_review"

    def __init__(self, reason: str, **details: Any) -> None:
        super().__init__(reason)
        self.reason = reason
        self.details = details


@dataclass(frozen=True, slots=True)
class IngestionJob:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    state: IngestionState
    failed_stage: IngestionState | None
    failure_class: FailureClass | None
    attempt_count: int
    error: Mapping[str, Any] | None
    stage_outputs: Mapping[str, Any]
    options: Mapping[str, Any]
    available_at: datetime
    lease_owner: str | None
    lease_expires_at: datetime | None
    finished_at: datetime | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1

    @classmethod
    def create(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        paper_version_id: UUID,
        asset_id: UUID,
        options: Mapping[str, Any],
        created_at: datetime,
        created_by: UUID | None,
    ) -> IngestionJob:
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            paper_version_id=paper_version_id,
            asset_id=asset_id,
            state=S.UPLOADED,
            failed_stage=None,
            failure_class=None,
            attempt_count=0,
            error=None,
            stage_outputs={},
            options=dict(options),
            available_at=created_at,
            lease_owner=None,
            lease_expires_at=None,
            finished_at=None,
            created_at=created_at,
            created_by=created_by,
        )

    @property
    def is_active(self) -> bool:
        return self.state in ACTIVE_STATES

    @property
    def is_finished(self) -> bool:
        return self.state in TERMINAL_STATES

    def _to(self, target: IngestionState, **changes: Any) -> IngestionJob:
        if target not in allowed_targets(self.state):
            raise InvalidTransitionError(
                f"an ingestion job cannot move from {self.state.value} to {target.value}"
            )
        finished = changes.pop("finished_at", None)
        if target in TERMINAL_STATES:
            finished = finished or changes.get("_now")
            # Nobody works on it any more, whoever made the last step.
            changes |= {"lease_owner": None, "lease_expires_at": None}
        changes.pop("_now", None)
        return replace(self, state=target, finished_at=finished, **changes)

    def advanced(self, outputs: Mapping[str, Any], now: datetime) -> IngestionJob:
        """The current stage finished; record its outputs and start on the next one."""
        target = next_stage(self.state)
        merged = _started({**self.stage_outputs, **outputs}, target)
        return self._to(
            target, stage_outputs=merged, failed_stage=None, failure_class=None,
            error=None, _now=now,
        )  # fmt: skip

    @property
    def was_interrupted(self) -> bool:
        """Whether a worker started on the current stage and never reported how it went: it was
        killed, or it ran out of memory. Without counting this as a failure, a file that kills
        its worker would be handed to one worker after the other for ever."""
        return self.stage_outputs.get(_IN_PROGRESS) == self.state.value

    def failed(
        self, failure: IngestionFailure, now: datetime, *, max_attempts: int
    ) -> IngestionJob:
        """Record a failure: retry later if the class allows and attempts remain."""
        attempts = self.attempt_count + 1
        stage = self.state if self.state in ACTIVE_STATES else self.failed_stage
        # Parts of the message can come from a file or a provider, and must be storable.
        error = {"message": printable_text(str(failure)),
                 "stage": stage.value if stage else None, **failure.details}  # fmt: skip
        outputs = _at_rest(self.stage_outputs)
        may_retry = is_retryable(failure.failure_class) and not failure.final
        if may_retry and attempts < max_attempts:
            return self._to(
                S.RETRY_PENDING, failed_stage=stage, failure_class=failure.failure_class,
                attempt_count=attempts, error=error, available_at=now + backoff(attempts),
                lease_owner=None, lease_expires_at=None, stage_outputs=outputs,
            )  # fmt: skip
        return self._to(
            S.FAILED, failed_stage=stage, failure_class=failure.failure_class,
            attempt_count=attempts, error=error, lease_owner=None, lease_expires_at=None, _now=now,
            stage_outputs=outputs,
        )  # fmt: skip

    def needs_review(
        self, reason: NeedsReview, outputs: Mapping[str, Any] | None = None
    ) -> IngestionJob:
        """Stop before persisting; what the stage produced is kept for the reviewer."""
        return self._to(
            S.NEEDS_REVIEW, failed_stage=self.state, error={"review_reason": reason.reason,
                                                           **reason.details},
            stage_outputs=_at_rest({**self.stage_outputs, **(outputs or {})}),
            lease_owner=None, lease_expires_at=None,
        )  # fmt: skip

    def waiting(self, until: datetime, reason: str | None = None) -> IngestionJob:
        """Stay in the current stage and come back later (e.g. while indexing catches up).

        This is not a failure and uses no attempt. ``reason`` tells people what the job waits
        for when that is something out of the ordinary, such as a store that is down.
        """
        error = {"message": reason, "stage": self.state.value, "waiting": True} if reason else None
        return replace(
            self, available_at=until, lease_owner=None, lease_expires_at=None, error=error,
            stage_outputs=_at_rest(self.stage_outputs),
        )  # fmt: skip

    def taken_up(self) -> IngestionJob:
        """A worker begins with the current stage of a job that was put down before it."""
        return replace(self, stage_outputs=_started(self.stage_outputs, self.state))

    def leased(self, worker_id: str, until: datetime) -> IngestionJob:
        return replace(self, lease_owner=worker_id, lease_expires_at=until)

    def resumed(self) -> IngestionJob:
        """Leave RETRY_PENDING for the stage that failed."""
        if self.state is not S.RETRY_PENDING or self.failed_stage is None:
            raise InvalidTransitionError("only a job waiting for a retry can resume")
        return self._to(
            self.failed_stage, stage_outputs=_started(self.stage_outputs, self.failed_stage)
        )

    def retry_requested(self, now: datetime) -> IngestionJob:
        """A person asks for a failed job to be tried again from the stage that failed."""
        if self.state is not S.FAILED:
            raise InvalidTransitionError("only a failed ingestion job can be retried")
        return self._to(S.RETRY_PENDING, available_at=now, finished_at=None)

    def approved(self, now: datetime) -> IngestionJob:
        if self.state is not S.NEEDS_REVIEW:
            raise InvalidTransitionError("only a job waiting for review can be approved")
        outputs = {**self.stage_outputs, "review_approved_at": now.isoformat()}
        return self._to(S.PERSISTING, stage_outputs=outputs, available_at=now, error=None,
                        failed_stage=None)  # fmt: skip

    def cancelled(self, now: datetime) -> IngestionJob:
        if self.is_finished:
            raise InvalidTransitionError(f"the job is already {self.state.value}")
        return self._to(
            S.CANCELLED, lease_owner=None, lease_expires_at=None, _now=now,
            stage_outputs=_at_rest(self.stage_outputs),
        )  # fmt: skip
