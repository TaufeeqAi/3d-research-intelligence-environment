import importlib.util
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import ModuleType
from uuid import uuid4

import pytest

from app.domain.common.errors import InvalidTransitionError
from app.domain.ingestion.models import (
    IngestionFailure,
    IngestionJob,
    NeedsReview,
    allowed_targets,
    backoff,
)
from app.domain.vocabulary import FailureClass, IngestionState
from app.infrastructure.postgres.tables.governance import (
    READY_INGESTION_STATES,
    UNFINISHED_INGESTION_STATES,
)

S = IngestionState
NOW = datetime(2026, 12, 8, 12, 0, tzinfo=UTC)
MIGRATION = Path(__file__).resolve().parents[3] / "migrations/versions"


def _migration() -> ModuleType:
    path = next(MIGRATION.glob("*_0003_ingestion_pipeline.py"))
    spec = importlib.util.spec_from_file_location("ingestion_migration", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _job() -> IngestionJob:
    return IngestionJob.create(
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        paper_version_id=uuid4(),
        asset_id=uuid4(),
        options={},
        created_at=NOW,
        created_by=None,
    )


def _at(state: IngestionState) -> IngestionJob:
    job = _job()
    while job.state is not state:
        job = job.advanced({}, NOW)
    return job


def test_the_database_enforces_exactly_the_domain_state_machine() -> None:
    domain = {(a.value, b.value) for a in IngestionState for b in allowed_targets(a)}
    assert set(_migration().TRANSITIONS) == domain


def test_the_migration_and_the_tables_agree_on_the_state_groups() -> None:
    migration = _migration()
    assert migration.UNFINISHED == UNFINISHED_INGESTION_STATES
    assert migration.READY == READY_INGESTION_STATES


def test_a_job_moves_through_every_stage_in_order() -> None:
    job = _job()
    seen = [job.state]
    while not job.is_finished:
        job = job.advanced({f"after_{job.state.value}": True}, NOW)
        seen.append(job.state)
    assert seen == [S.UPLOADED, S.VALIDATING, S.PARSING, S.EXTRACTING, S.VERIFYING,
                    S.PERSISTING, S.INDEXING, S.COMPLETED]  # fmt: skip
    assert job.finished_at == NOW
    assert job.stage_outputs["after_PARSING"] is True


def test_a_retryable_failure_waits_and_resumes_at_the_stage_that_failed() -> None:
    job = _at(S.EXTRACTING).failed(
        IngestionFailure(FailureClass.PROVIDER_ERROR, "overloaded"), NOW, max_attempts=3
    )
    assert job.state is S.RETRY_PENDING
    assert job.failed_stage is S.EXTRACTING
    assert job.attempt_count == 1
    assert job.available_at == NOW + backoff(1)
    assert job.finished_at is None
    assert job.resumed().state is S.EXTRACTING


def test_invalid_input_is_not_retried_automatically() -> None:
    job = _at(S.PARSING).failed(
        IngestionFailure(FailureClass.INVALID_INPUT, "not a PDF"), NOW, max_attempts=3
    )
    assert job.state is S.FAILED
    assert job.failed_stage is S.PARSING
    assert job.finished_at == NOW


def test_attempts_run_out() -> None:
    job = _at(S.EXTRACTING)
    for _ in range(3):
        job = job.failed(IngestionFailure(FailureClass.TIMEOUT, "slow"), NOW, max_attempts=3)
        if job.state is S.RETRY_PENDING:
            job = job.resumed()
    assert job.state is S.FAILED
    assert job.attempt_count == 3


def test_a_person_can_retry_a_failed_job_from_its_stage() -> None:
    failed = _at(S.VERIFYING).failed(
        IngestionFailure(FailureClass.INVALID_INPUT, "bad"), NOW, max_attempts=1
    )
    later = NOW + timedelta(hours=1)
    retried = failed.retry_requested(later)
    assert retried.state is S.RETRY_PENDING
    assert retried.finished_at is None
    assert retried.available_at == later
    assert retried.resumed().state is S.VERIFYING


def test_review_keeps_the_outputs_and_approval_resumes_at_persisting() -> None:
    job = _at(S.VERIFYING).needs_review(
        NeedsReview("few items located", located_share=0.2), {"verification_key": "k"}
    )
    assert job.state is S.NEEDS_REVIEW
    assert job.stage_outputs["verification_key"] == "k"
    assert job.error == {"review_reason": "few items located", "located_share": 0.2}
    approved = job.approved(NOW)
    assert approved.state is S.PERSISTING
    assert approved.stage_outputs["review_approved_at"] == NOW.isoformat()


@pytest.mark.parametrize("state", [S.COMPLETED, S.CANCELLED])
def test_a_finished_job_cannot_be_cancelled_or_retried(state: IngestionState) -> None:
    job = _at(S.INDEXING).advanced({}, NOW) if state is S.COMPLETED else _job().cancelled(NOW)
    with pytest.raises(InvalidTransitionError):
        job.cancelled(NOW)
    with pytest.raises(InvalidTransitionError):
        job.retry_requested(NOW)


def test_stages_cannot_be_skipped() -> None:
    with pytest.raises(InvalidTransitionError):
        _job()._to(S.PERSISTING)


def test_a_job_whose_worker_died_is_recognized_until_it_is_put_down() -> None:
    job = _job()
    assert not job.was_interrupted  # nobody has started on it
    working = job.advanced({}, NOW)
    assert working.was_interrupted  # as whoever claims it next would find it
    failure = IngestionFailure(FailureClass.INTERNAL_ERROR, "stopped")
    for resting in (
        working.failed(failure, NOW, max_attempts=3),
        working.failed(failure, NOW, max_attempts=1),
        working.waiting(NOW),
        working.cancelled(NOW),
        working.needs_review(NeedsReview("look")),
    ):
        assert not resting.was_interrupted
        assert "in_progress" not in resting.stage_outputs
    resumed = working.failed(failure, NOW, max_attempts=3).resumed()
    assert resumed.was_interrupted


def test_a_job_that_had_been_put_down_is_marked_when_a_worker_takes_it_up() -> None:
    """Otherwise a file that waited once could kill one worker after the other uncounted."""
    waiting = _at(S.PARSING).waiting(NOW, "the file store is down")
    assert not waiting.was_interrupted
    assert waiting.taken_up().was_interrupted


def test_an_error_message_is_stored_without_characters_that_cannot_be_stored() -> None:
    failure = IngestionFailure(FailureClass.PARSER_ERROR, "bad \x00 name \u202e of a font")
    failed = _job().advanced({}, NOW).failed(failure, NOW, max_attempts=1)
    assert failed.error is not None
    assert failed.error["message"] == "bad  name  of a font"


def test_backoff_grows_and_is_capped() -> None:
    assert backoff(1) == timedelta(seconds=30)
    assert backoff(2) == timedelta(seconds=60)
    assert backoff(20) == timedelta(seconds=1800)
