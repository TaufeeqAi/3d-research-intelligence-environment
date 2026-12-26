"""The ingestion worker's side of workflow A: run one job through its stages.

Each stage reads what earlier stages produced (identifiers on the job, artifacts in object
storage), does its work, and commits the job's move to the next stage. Stages that write
canonical records do so in the same transaction as that move, so a stage either happened
completely or not at all, and repeating a job never duplicates records (ADR-018):

    UPLOADED → VALIDATING → PARSING → EXTRACTING → VERIFYING → PERSISTING → INDEXING → COMPLETED

* PARSING reuses an earlier parse of the same file by the same parser and settings.
* EXTRACTING reuses an earlier succeeded extraction of that parse with the same extractor
  identity; then VERIFYING and PERSISTING have nothing to do.
* Failures are classified. Retryable ones come back after a backoff, at the stage that failed.
* An outage of the platform itself (the file store, the database) is not a failure of the paper:
  the job waits in its stage, without using an attempt, until the dependency is back.
* A worker asked to stop finishes the stage it is in and hands the job back at once.
"""

import logging
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from decimal import Decimal
from functools import partial
from typing import Any
from uuid import UUID

from app.application.access import Clock, utc_now
from app.application.claims.service import claim_snapshot
from app.application.ingestion import artifacts
from app.application.observation import SILENT, TRACEPARENT, Observer, Step, StepRecord
from app.application.ports import (
    BlobStore,
    ClaimedJob,
    DocumentParser,
    Extractor,
    OutboxDelivery,
    SupportVerifier,
    TaskModels,
    UnitOfWork,
    UnitOfWorkFactory,
)
from app.domain.ai.budget import TokenBudget
from app.domain.claims.models import Claim, ClaimEvidence, ClaimReview
from app.domain.common.errors import (
    DomainError,
    InvalidInputError,
    InvariantViolationError,
    NotFoundError,
    UnavailableError,
)
from app.domain.common.ids import new_id
from app.domain.common.numbers import first_number
from app.domain.common.text import normalize_text
from app.domain.documents.locate import QuoteLocator
from app.domain.documents.models import DocumentFigure, DocumentSection, DocumentTable
from app.domain.documents.parsed import ParsedDocument, sha256_hex
from app.domain.extraction.contracts import SupportQuestion, SupportVerdict
from app.domain.extraction.models import (
    Condition,
    ConditionSet,
    Entity,
    EntityAlias,
    EntityMentionRecord,
    EvidenceLink,
    Experiment,
    ExtractionRun,
    ResearchQuestion,
    Result,
)
from app.domain.extraction.schema import PaperExtraction
from app.domain.extraction.verification import MIN_LOCATED_SHARE, Verifier, name_key
from app.domain.ingestion.models import IngestionFailure, IngestionJob, NeedsReview
from app.domain.library.identifiers import PaperIdentifier, normalize_identifier
from app.domain.library.models import BoundingBox, CellRef, EvidenceSpan, ParseRun
from app.domain.vocabulary import (
    ActorKind,
    AliasKind,
    ClaimType,
    ConditionValueSource,
    EntityStatus,
    EntityType,
    EpistemicStatus,
    EvidenceRole,
    FailureClass,
    IngestionState,
    MetricDirection,
    Origin,
    PaperIdentifierScheme,
    ParseStatus,
    QuestionKind,
    ReviewStatus,
    RunStatus,
    SpanKind,
    ValueOrigin,
    VerificationStatus,
    VerifierKind,
)

logger = logging.getLogger(__name__)

type StoreFactory = Callable[[UUID], BlobStore]

S = IngestionState
_CODE_VERIFIER = "code:evidence-policy"
_CODE_VERIFIER_VERSION = "1.0"
# Pages with hidden text that are listed one by one; the count of characters covers them all.
_MAX_HIDDEN_NOTES = 50
_CONDITION_KEY_CHARS = "abcdefghijklmnopqrstuvwxyz0123456789_"


@dataclass(frozen=True, slots=True)
class PipelineSettings:
    max_attempts: int = 3
    lease_seconds: int = 900
    token_budget: int = 400_000
    min_located_share: float = MIN_LOCATED_SHARE
    indexing_poll_seconds: float = 5.0
    # How long a job rests before it tries a dependency that was down again.
    outage_poll_seconds: float = 30.0


class LostLease(Exception):  # noqa: N818 - a signal, not an error
    """Somebody else changed the job (a cancel, or another worker after the lease expired)."""


class _Wait(Exception):  # noqa: N818 - a signal, not an error
    def __init__(self, until: datetime, reason: str | None = None) -> None:
        super().__init__("waiting")
        self.until = until
        self.reason = reason


def _never() -> bool:
    return False


class _ReviewRequired(NeedsReview):
    def __init__(self, reason: str, outputs: Mapping[str, Any], **details: Any) -> None:
        super().__init__(reason, **details)
        self.outputs = outputs


def _as_failure(error: Exception) -> IngestionFailure:
    """The failure class of whatever stopped a stage."""
    if isinstance(error, IngestionFailure):
        return error
    if isinstance(error, (InvariantViolationError, InvalidInputError)):
        return IngestionFailure(FailureClass.EXTRACTION_SCHEMA_VIOLATION, error.detail)
    return IngestionFailure(
        FailureClass.INTERNAL_ERROR, f"unexpected error: {type(error).__name__}"
    )


def _note_job(record: StepRecord, job: IngestionJob | None, now: datetime) -> None:
    if job is None:
        record.note(outcome="lost")
        return
    outcome = "waiting" if job.is_active else job.state.value.lower()
    record.note(
        outcome=outcome,
        failure_class=job.failure_class.value if job.failure_class is not None else None,
    )
    if job.is_finished or job.state is S.NEEDS_REVIEW:
        record.note(seconds_since_upload=(now - job.created_at).total_seconds())


class IngestionPipeline:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        parser: DocumentParser,
        extractor: Extractor,
        verifier: SupportVerifier | None,
        settings: PipelineSettings | None = None,
        clock: Clock = utc_now,
        *,
        models: TaskModels | None = None,
        observer: Observer = SILENT,
    ) -> None:
        """``extractor`` and ``verifier`` are the deployment's own; ``models``, when given,
        chooses per workspace instead (ADR-027)."""
        self._uow = uow
        self._stores = stores
        self._parser = parser
        self._extractor = extractor
        self._verifier = verifier
        self._models = models
        self._observer = observer
        self._settings = settings or PipelineSettings()
        self._clock = clock
        self._stages: dict[IngestionState, Callable[[IngestionJob, str], IngestionJob]] = {
            S.UPLOADED: self._uploaded,
            S.VALIDATING: self._validate,
            S.PARSING: self._parse,
            S.EXTRACTING: self._extract,
            S.VERIFYING: self._verify,
            S.PERSISTING: self._persist,
            S.INDEXING: self._index,
        }

    # ------------------------------------------------------------------ driving
    def process(
        self,
        claimed: ClaimedJob,
        worker_id: str,
        should_stop: Callable[[], bool] = _never,
    ) -> IngestionJob | None:
        """Run the job until it finishes, waits, needs review or fails. None if it was lost.

        ``should_stop`` is asked between stages: when it says yes, the job is handed back where
        it is, ready for another worker. Raises UnavailableError when the database is down: then
        nothing about the job could be saved, and its lease lets a worker take it up again.
        """
        with self._uow.begin(claimed.tenant_id) as uow:
            job = uow.ingestion.get_job(claimed.workspace_id, claimed.job_id)
        if job is None or job.lease_owner != worker_id:
            return None
        if (wait := self._wait_for(self._delivery(job))) is not None:
            # Not a step: the look is repeated every few seconds for as long as the index is
            # behind, and each would add to the trace of the upload.
            return self._look_again_later(job, wait)
        # The job continues the trace of the request that asked for it.
        with self._observer.step(
            Step.INGESTION_JOB,
            follows=job.options.get(TRACEPARENT),
            job_id=str(job.id),
            tenant_id=str(job.tenant_id),
            workspace_id=str(job.workspace_id),
            paper_version_id=str(job.paper_version_id),
            attempt=job.attempt_count + 1,
        ) as record:
            after = self._run(job, worker_id, should_stop)
            _note_job(record, after, self._clock())
            return after

    def _run(
        self, job: IngestionJob, worker_id: str, should_stop: Callable[[], bool]
    ) -> IngestionJob | None:
        try:
            if job.was_interrupted:
                raise IngestionFailure(
                    FailureClass.INTERNAL_ERROR, "the worker stopped in the middle of this stage"
                )
            if job.state is S.RETRY_PENDING:
                job = self._save(job.resumed(), worker_id)
            elif job.state is not S.UPLOADED:  # nothing of the file has been touched there
                job = self._save(job.taken_up(), worker_id)
            while job.state in self._stages:
                if should_stop():
                    logger.info("ingestion.handed_back job_id=%s stage=%s", job.id, job.state.value)
                    return self._save(job.waiting(self._clock()), None)
                job = self._stage(job, worker_id)
            return job
        except LostLease:
            logger.info("ingestion.lease_lost job_id=%s", job.id)
            return None
        except _Wait as wait:
            return self._save(job.waiting(wait.until, wait.reason), None)
        except UnavailableError as outage:
            return self._pause(job, outage)
        except _ReviewRequired as review:
            return self._save(job.needs_review(review, review.outputs), None)
        except Exception as error:
            failure = _as_failure(error)
            if failure.failure_class is FailureClass.INTERNAL_ERROR:
                logger.exception("ingestion.stage_crashed job_id=%s", job.id)
            return self._fail(job, failure)

    def _stage(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        """Run the job's current stage and report how it went."""
        with self._observer.step(Step.INGESTION_STAGE, stage=job.state.value) as record:
            try:
                after = self._stages[job.state](job, worker_id)
            except _Wait, UnavailableError:  # for the index, or for a dependency that is down
                record.note(outcome="waiting")
                raise
            except _ReviewRequired:
                record.note(outcome="needs_review")
                raise
            except LostLease:
                record.note(outcome="lost")
                raise
            except Exception as error:
                record.note(outcome="failed", failure_class=_as_failure(error).failure_class.value)
                raise
            record.note(outcome="completed")
            return after

    def _pause(self, job: IngestionJob, outage: UnavailableError) -> IngestionJob | None:
        """Wait for a dependency without counting an attempt against the paper."""
        logger.warning("ingestion.paused job_id=%s stage=%s", job.id, job.state.value)
        until = self._clock() + timedelta(seconds=self._settings.outage_poll_seconds)
        try:
            return self._save(job.waiting(until, outage.detail), None)
        except LostLease:
            return None

    def _fail(self, job: IngestionJob, failure: IngestionFailure) -> IngestionJob | None:
        logger.warning(
            "ingestion.stage_failed job_id=%s stage=%s failure_class=%s",
            job.id, job.state.value, failure.failure_class.value,
        )  # fmt: skip
        try:
            return self._save(
                job.failed(failure, self._clock(), max_attempts=self._settings.max_attempts),
                None,
            )
        except LostLease:
            return None

    def _save(
        self, job: IngestionJob, worker_id: str | None, uow: UnitOfWork | None = None
    ) -> IngestionJob:
        if worker_id is not None and not job.is_finished:
            job = job.leased(
                worker_id, self._clock() + timedelta(seconds=self._settings.lease_seconds)
            )
        if uow is not None:
            saved = uow.ingestion.save_job(job)
        else:
            with self._uow.begin(job.tenant_id) as fresh:
                saved = fresh.ingestion.save_job(job)
        if saved is None:
            raise LostLease
        return saved

    def _advance(
        self,
        job: IngestionJob,
        worker_id: str,
        outputs: Mapping[str, Any] | None = None,
        uow: UnitOfWork | None = None,
    ) -> IngestionJob:
        return self._save(job.advanced(outputs or {}, self._clock()), worker_id, uow)

    def _store(self, job: IngestionJob) -> BlobStore:
        return self._stores(job.tenant_id)

    # ------------------------------------------------------------------- stages
    def _uploaded(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        return self._advance(job, worker_id)

    def _validate(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        """Locator rule R1 for the file itself, and the cheap checks of ADR-020."""
        with self._uow.begin(job.tenant_id) as uow:
            asset = uow.library.get_asset(job.workspace_id, job.asset_id)
        if asset is None:  # pragma: no cover - the foreign key guarantees it
            raise IngestionFailure(FailureClass.INTERNAL_ERROR, "the job's file record is gone")
        data = self._read(job, asset.storage_key, "the uploaded file")
        if sha256_hex(data) != asset.sha256 or len(data) != asset.byte_size:
            raise IngestionFailure(
                FailureClass.INVALID_INPUT,
                "the stored file does not match its recorded checksum (rule R1)",
            )
        if b"%PDF-" not in data[:1024]:
            raise IngestionFailure(FailureClass.INVALID_INPUT, "the file is not a PDF")
        return self._advance(job, worker_id, {"checksum_verified": True})

    def _parse(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        with self._uow.begin(job.tenant_id) as uow:
            asset = uow.library.get_asset(job.workspace_id, job.asset_id)
            assert asset is not None  # noqa: S101 - validated in the previous stage
            existing = uow.library.find_parse_run(
                asset.id, self._parser.name, self._parser.version, self._parser.config_hash
            )
            if existing is not None:
                return self._advance(
                    job, worker_id, {"parse_run_id": str(existing.id), "parse_reused": True}, uow
                )
        data = self._read(job, asset.storage_key, "the uploaded file")
        started = self._clock()
        document = self._parser.parse(data)
        parse_run_id = new_id()
        blob = document.encode()
        key = artifacts.parse_output_key(job.tenant_id, job.workspace_id, parse_run_id)
        self._store(job).put(key, blob, "application/gzip")

        with self._uow.begin(job.tenant_id) as uow:
            parse_run = ParseRun(
                id=parse_run_id,
                tenant_id=job.tenant_id,
                workspace_id=job.workspace_id,
                paper_version_id=job.paper_version_id,
                asset_id=job.asset_id,
                parser_name=self._parser.name,
                parser_version=self._parser.version,
                parser_config_hash=self._parser.config_hash,
                output_storage_key=key,
                output_hash=sha256_hex(blob),
                status=ParseStatus.SUCCEEDED,
                page_coordinate_system="pdf_points_origin_top_left",
                created_at=started,
                created_by=None,
                page_count=document.page_count,
            )
            uow.library.add_parse_run(parse_run)
            sections, tables, figures = _structure(parse_run, document, self._clock())
            uow.library.add_structure(sections, tables, figures)
            metadata = self._apply_metadata(uow, job, document)
            uow.activity.record(
                actor=None,
                action="parse_run.created",
                object_type="parse_run",
                object_id=parse_run.id,
                workspace_id=job.workspace_id,
                after={
                    "paper_version_id": str(job.paper_version_id),
                    "parser": f"{parse_run.parser_name} {parse_run.parser_version}",
                    "pages": document.page_count,
                    "sections": len(sections),
                    "tables": len(tables),
                    "figures": len(figures),
                },
            )
            outputs = {"parse_run_id": str(parse_run.id), "metadata": metadata}
            return self._advance(job, worker_id, {**outputs, **_visibility(document)}, uow)

    def _adapters(self, job: IngestionJob) -> tuple[Extractor, SupportVerifier | None]:
        """The workspace's extractor and support check, chosen when the stage starts."""
        if self._models is None:
            return self._extractor, self._verifier
        return self._models.extraction(job.tenant_id, job.workspace_id)

    def _extract(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        extractor, _ = self._adapters(job)
        identity = extractor.identity
        parse_run_id = UUID(job.stage_outputs["parse_run_id"])
        with self._uow.begin(job.tenant_id) as uow:
            # First, so that an earlier result is reused only from the job's own workspace.
            parse_run = self._parse_run(uow, job, parse_run_id)
            existing = uow.extraction.find_succeeded_run(parse_run.id, identity.config_hash)
            if existing is not None:
                return self._advance(
                    job, worker_id,
                    {"extraction_run_id": str(existing.id), "extraction_reused": True}, uow,
                )  # fmt: skip
            self._close_abandoned_runs(uow, job, parse_run_id)
            uow.extraction.register_prompt(
                identity.prompt_name, identity.prompt_version, identity.prompt_template,
                identity.prompt_hash,
            )  # fmt: skip
            schema = PaperExtraction.model_json_schema()
            uow.extraction.register_schema(
                identity.schema_name, identity.schema_version, schema,
                sha256_hex(artifacts.dump(schema)),
            )  # fmt: skip
            uow.extraction.register_model(
                identity.provider, identity.model_name, identity.model_version or "unversioned",
                "extraction",
            )  # fmt: skip
            run = ExtractionRun(
                id=new_id(),
                tenant_id=job.tenant_id,
                workspace_id=job.workspace_id,
                parse_run_id=parse_run.id,
                provider=identity.provider,
                model_name=identity.model_name,
                model_version=identity.model_version,
                prompt_name=identity.prompt_name,
                prompt_version=identity.prompt_version,
                schema_name=identity.schema_name,
                schema_version=identity.schema_version,
                config_hash=identity.config_hash,
                status=RunStatus.RUNNING,
                token_usage=None,
                cost_estimate_usd=None,
                error=None,
                report=None,
                output_storage_key=None,
                started_at=self._clock(),
                finished_at=None,
                created_at=self._clock(),
                created_by=None,
            )
            uow.extraction.add_run(run)

        try:
            document = self._document(job, parse_run)
            outcome = extractor.extract(document, token_budget=self._settings.token_budget)
        except Exception as error:
            # Whatever went wrong, the run is over: it must not be shown as running for ever.
            if isinstance(error, IngestionFailure):
                failure = error
            else:
                failure = IngestionFailure(
                    FailureClass.INTERNAL_ERROR,
                    error.detail
                    if isinstance(error, DomainError)
                    else "the extraction stopped unexpectedly",
                )
            with self._uow.begin(job.tenant_id) as uow:
                uow.extraction.finish_run(
                    _finished(run, RunStatus.FAILED, self._clock(), error={
                        "failure_class": failure.failure_class.value, "message": str(failure)})
                )  # fmt: skip
            raise
        key = artifacts.extraction_output_key(job.tenant_id, job.workspace_id, run.id)
        self._store(job).put(
            key,
            artifacts.dump(
                {
                    "extraction": outcome.extraction.model_dump(mode="json"),
                    "usage": outcome.usage(),
                    "notes": dict(outcome.notes),
                }
            ),
            "application/json",
        )
        return self._advance(
            job,
            worker_id,
            {
                "extraction_run_id": str(run.id),
                "extraction_output_key": key,
                "token_usage": outcome.usage(),
                "cost_estimate_usd": str(outcome.cost_estimate_usd)
                if outcome.cost_estimate_usd is not None
                else None,
            },
        )

    def _close_abandoned_runs(self, uow: UnitOfWork, job: IngestionJob, parse_run_id: UUID) -> None:
        """Finish the runs of earlier attempts whose worker died before it could.

        A paper version has one unfinished job at a time, so a run of this parse that is still
        marked running when extraction starts again belongs to an attempt that is gone. If that
        worker is only slow (its lease expired), it finds out at its next save.
        """
        for run in uow.extraction.list_runs(job.workspace_id, job.paper_version_id):
            if run.parse_run_id == parse_run_id and run.status is RunStatus.RUNNING:
                uow.extraction.finish_run(
                    _finished(run, RunStatus.FAILED, self._clock(), error={
                        "failure_class": FailureClass.INTERNAL_ERROR.value,
                        "message": "the worker stopped before the extraction finished"})
                )  # fmt: skip

    def _verify(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        if job.stage_outputs.get("extraction_reused"):
            return self._advance(job, worker_id)
        with self._uow.begin(job.tenant_id) as uow:
            parse_run = self._parse_run(uow, job, UUID(job.stage_outputs["parse_run_id"]))
        document = self._document(job, parse_run)
        extraction = self._extraction(job)
        plan = Verifier(document).plan(extraction)

        verdicts: dict[str, SupportVerdict] = {}
        verifier_info: dict[str, str] | None = None
        _, verifier = self._adapters(job)
        if verifier is not None:
            questions = _support_questions(plan, document)
            if questions:
                # The check draws on what the extraction left of the paper's budget.
                usage = job.stage_outputs.get("token_usage") or {}
                budget = TokenBudget(
                    self._settings.token_budget,
                    "the support check with the extraction before it",
                    spent=sum(usage.values()),
                )
                verdicts = {v.key: v for v in verifier.check(questions, budget=budget)}
            verifier_info = {
                "verifier_id": verifier.identity.verifier_id,
                "version": verifier.identity.version,
            }
        record = artifacts.verification_record(plan, verdicts, verifier_info)
        run_id = UUID(job.stage_outputs["extraction_run_id"])
        key = artifacts.verification_key(job.tenant_id, job.workspace_id, run_id)
        self._store(job).put(key, artifacts.dump(record), "application/json")
        outputs = {"verification_key": key, "verification_summary": plan.summary()}
        approved = job.stage_outputs.get("review_approved_at") is not None
        if plan.located_share < self._settings.min_located_share and not approved:
            raise _ReviewRequired(
                "fewer than half of the extracted items could be found in the document; "
                "a reviewer must decide whether to keep them",
                outputs,
                located_share=round(plan.located_share, 4),
            )
        return self._advance(job, worker_id, outputs)

    def _persist(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        if job.stage_outputs.get("extraction_reused"):
            return self._advance(job, worker_id, {"persisted": "reused"})
        run_id = UUID(job.stage_outputs["extraction_run_id"])
        with self._uow.begin(job.tenant_id) as uow:
            parse_run = self._parse_run(uow, job, UUID(job.stage_outputs["parse_run_id"]))
        document = self._document(job, parse_run)
        extraction = self._extraction(job)
        record = artifacts.load(
            self._read(job, job.stage_outputs["verification_key"], "the verification record")
        )
        with self._uow.begin(job.tenant_id) as uow:
            run = uow.extraction.get_run(job.workspace_id, run_id)
            if run is None:
                raise IngestionFailure(FailureClass.INTERNAL_ERROR, "the extraction run is gone")
            if run.status is RunStatus.SUCCEEDED:
                # Persisted by an earlier attempt whose job update was lost: nothing to repeat.
                return self._advance(job, worker_id, {"persisted": "earlier_attempt"}, uow)
            if run.status is not RunStatus.RUNNING:
                raise IngestionFailure(
                    FailureClass.INVALID_INPUT,
                    f"the extraction run is {run.status.value} and cannot be persisted",
                )
            persister = _Persister(uow, job, run, parse_run, document, extraction, record,
                                   self._clock())  # fmt: skip
            report = persister.execute()
            usage = job.stage_outputs.get("token_usage")
            cost = job.stage_outputs.get("cost_estimate_usd")
            uow.extraction.finish_run(
                _finished(
                    run, RunStatus.SUCCEEDED, self._clock(),
                    report={**report, "verification": record["summary"]},
                    token_usage=usage, cost=Decimal(cost) if cost else None,
                    output_key=job.stage_outputs.get("extraction_output_key"),
                )
            )  # fmt: skip
            event_id = uow.activity.record(
                actor=None,
                action="paper_version.ingested",
                object_type="paper_version",
                object_id=job.paper_version_id,
                workspace_id=job.workspace_id,
                after={"extraction_run_id": str(run.id), "ingestion_job_id": str(job.id),
                       "parse_run_id": str(parse_run.id),
                       **{k: v for k, v in report.items() if k.endswith("_count")}},
            )  # fmt: skip
            return self._advance(
                job, worker_id, {"persisted": report, "ingested_event_id": str(event_id)}, uow
            )

    def _index(self, job: IngestionJob, worker_id: str) -> IngestionJob:
        """Done when the outbox has delivered the ingestion event to every projection."""
        delivery = self._delivery(job)
        if delivery is OutboxDelivery.GIVEN_UP:
            raise IngestionFailure(
                FailureClass.INTERNAL_ERROR,
                "the paper was stored, but the search index and the graph could not be updated",
                final=True,  # the delivery had its own, longer row of attempts
            )
        if (wait := self._wait_for(delivery)) is not None:
            raise wait
        return self._advance(job, worker_id)

    def _delivery(self, job: IngestionJob) -> OutboxDelivery | None:
        """How far the event that the paper was stored is. None when the job waits for none."""
        event = job.stage_outputs.get("ingested_event_id")
        if job.state is not S.INDEXING or event is None:
            return None
        with self._uow.begin(job.tenant_id) as uow:
            return uow.ingestion.outbox_delivery(UUID(event))

    def _wait_for(self, delivery: OutboxDelivery | None) -> _Wait | None:
        if delivery not in (OutboxDelivery.PENDING, OutboxDelivery.RETRYING):
            return None
        return _Wait(
            self._clock() + timedelta(seconds=self._settings.indexing_poll_seconds),
            "updating the search index and the graph failed and is tried again"
            if delivery is OutboxDelivery.RETRYING
            else None,
        )

    def _look_again_later(self, job: IngestionJob, wait: _Wait) -> IngestionJob | None:
        try:
            return self._save(job.waiting(wait.until, wait.reason), None)
        except LostLease:
            return None

    # ------------------------------------------------------------------ helpers
    def _read(self, job: IngestionJob, key: str, what: str) -> bytes:
        """An object of the job's workspace. The store itself only knows the tenant."""
        if not key.startswith(artifacts.workspace_prefix(job.tenant_id, job.workspace_id)):
            raise IngestionFailure(
                FailureClass.INTERNAL_ERROR, f"{what} does not belong to the workspace of the job"
            )
        try:
            return self._store(job).get(key)
        except NotFoundError as error:
            raise IngestionFailure(
                FailureClass.INTERNAL_ERROR, f"{what} is missing from object storage"
            ) from error

    def _parse_run(self, uow: UnitOfWork, job: IngestionJob, parse_run_id: UUID) -> ParseRun:
        parse_run = uow.library.get_parse_run(job.workspace_id, parse_run_id)
        if parse_run is None or parse_run.output_storage_key is None:
            raise IngestionFailure(FailureClass.INTERNAL_ERROR, "the parse run output is gone")
        return parse_run

    def _document(self, job: IngestionJob, parse_run: ParseRun) -> ParsedDocument:
        assert parse_run.output_storage_key is not None  # noqa: S101
        blob = self._read(job, parse_run.output_storage_key, "the parse output")
        if parse_run.output_hash and sha256_hex(blob) != parse_run.output_hash:
            raise IngestionFailure(
                FailureClass.INTERNAL_ERROR, "the stored parse output does not match its hash"
            )
        return ParsedDocument.decode(blob)

    def _extraction(self, job: IngestionJob) -> PaperExtraction:
        blob = self._read(job, job.stage_outputs["extraction_output_key"], "the extraction output")
        return PaperExtraction.model_validate(artifacts.load(blob)["extraction"])

    def _apply_metadata(
        self, uow: UnitOfWork, job: IngestionJob, document: ParsedDocument
    ) -> dict[str, Any]:
        """Bibliographic fields found in the document. Never overrides what a person entered."""
        applied: dict[str, Any] = {}
        version = uow.library.get_version(job.workspace_id, job.paper_version_id)
        paper = uow.library.get_paper(job.workspace_id, version.paper_id) if version else None
        if paper is None:  # pragma: no cover - guaranteed by foreign keys
            return applied
        meta = document.metadata
        if (
            job.options.get("title_from_document")
            and meta.title
            and meta.title != paper.title
            and uow.library.update_paper_title(paper, meta.title[:500])
        ):
            applied["title"] = meta.title[:500]
        if meta.authors:
            applied["authors"] = uow.library.add_authors(
                paper.id, paper.tenant_id, paper.workspace_id, list(meta.authors)
            )
        found: list[PaperIdentifier] = []
        for scheme, raw in (
            (PaperIdentifierScheme.DOI, meta.doi),
            (PaperIdentifierScheme.ARXIV_ID, meta.arxiv_id),
        ):
            if not raw:
                continue
            try:
                identifier = normalize_identifier(scheme, raw)
            except DomainError:
                continue
            owners = uow.library.find_papers_by_identifiers(job.workspace_id, [identifier])
            if not owners or owners == {paper.id}:
                found.append(identifier)
        if found:
            uow.library.add_identifiers(paper, found)
            applied["identifiers"] = [f"{i.scheme.value}:{i.value}" for i in found]
        return applied


# --------------------------------------------------------------------------- helpers
def _finished(
    run: ExtractionRun,
    status: RunStatus,
    at: datetime,
    *,
    error: Mapping[str, Any] | None = None,
    report: Mapping[str, Any] | None = None,
    token_usage: Mapping[str, Any] | None = None,
    cost: Decimal | None = None,
    output_key: str | None = None,
) -> ExtractionRun:

    return replace(
        run,
        status=status,
        finished_at=at,
        error=error,
        report=report,
        token_usage=token_usage,
        cost_estimate_usd=cost,
        output_storage_key=output_key,
    )


def _structure(
    parse_run: ParseRun, document: ParsedDocument, now: datetime
) -> tuple[list[DocumentSection], list[DocumentTable], list[DocumentFigure]]:
    ids = {section.ordinal: new_id() for section in document.sections}

    def common(**values: Any) -> dict[str, Any]:
        return {
            "tenant_id": parse_run.tenant_id,
            "workspace_id": parse_run.workspace_id,
            "parse_run_id": parse_run.id,
            "created_at": now,
            "created_by": None,
            **values,
        }

    sections = [
        DocumentSection(
            **common(
                id=ids[s.ordinal],
                parent_section_id=ids.get(s.parent_ordinal) if s.parent_ordinal is not None
                else None,
                ordinal=s.ordinal,
                heading_text=s.heading,
                level=max(s.level, 1),
                section_kind=s.kind,
                page_start=s.page_start,
                page_end=s.page_end,
            )
        )
        for s in document.sections
    ]  # fmt: skip

    def section_id(offset: int | None) -> UUID | None:
        if offset is None:
            return None
        section = document.section_at(offset)
        return ids[section.ordinal] if section else None

    tables = [
        DocumentTable(
            **common(
                id=new_id(),
                section_id=section_id(t.caption_start),
                label=t.label,
                caption_text=t.caption,
                page=t.page,
                bounding_box=_box_json(t.page, t.box),
                cells=[
                    {"row": c.row, "column": c.column, "row_span": c.row_span,
                     "col_span": c.col_span, "text": c.text, "is_header": c.is_header,
                     "header_path": t.header_path(c), "box": list(c.box) if c.box else None}
                    for c in t.cells
                ],
            )
        )
        for t in document.tables
    ]  # fmt: skip
    figures = [
        DocumentFigure(
            **common(
                id=new_id(),
                section_id=section_id(f.caption_start),
                label=f.label,
                caption_text=f.caption,
                page=f.page,
                bounding_box=_box_json(f.page, f.box),
            )
        )
        for f in document.figures
    ]
    return sections, tables, figures


def _visibility(document: ParsedDocument) -> dict[str, Any]:
    """What the person who uploaded the file should know about its text: that parts of it cannot
    be seen on the page and were left out, or can be seen only as a picture."""
    notes: dict[str, Any] = {}
    if document.hidden_text:
        notes["hidden_text"] = [
            {"page": hidden.page, "reason": hidden.reason.value, "characters": hidden.characters}
            for hidden in document.hidden_text[:_MAX_HIDDEN_NOTES]
        ]
        notes["hidden_characters"] = sum(h.characters for h in document.hidden_text)
    if document.text_over_images:
        notes["pages_with_text_over_images"] = [
            page.number
            for page in document.pages
            if document.is_over_image(page.text_start, page.text_end)
        ]
    return notes


def _box_json(page: int, box: tuple[float, float, float, float] | None) -> dict[str, Any] | None:
    if box is None:
        return None
    return {"page": page, "x0": box[0], "y0": box[1], "x1": box[2], "y1": box[3]}


def _support_questions(plan: Any, document: ParsedDocument) -> list[SupportQuestion]:
    """V3 is asked only about evidence that already passed V1 and V2."""
    questions: list[SupportQuestion] = []
    for item in plan.items:
        if item.kind == "entity":
            continue
        for check in item.checks:
            if not check.passed:
                continue
            evidence = check.evidence
            if evidence.match is not None:
                context = document.context(evidence.match.char_start, evidence.match.char_end)
                section = document.section_at(evidence.match.char_start)
            else:
                table = document.table(evidence.table_ordinal or 0)
                cell = evidence.cell
                header = " / ".join(table.header_path(cell)) if table and cell else ""
                context = f"{table.caption if table else ''}\nCell headers: {header}"
                section = document.section_at(table.caption_start or 0) if table else None
            questions.append(
                SupportQuestion(
                    key=f"{item.kind}:{item.index}:{evidence.key}",
                    proposition=item.statement,
                    evidence=evidence.text,
                    context=context,
                    section=section.heading if section else None,
                )
            )
    return questions


def _link_state(check: Mapping[str, Any], verifier: Mapping[str, Any]) -> dict[str, Any]:
    """Verification status of one evidence link from the checks recorded for it."""
    details = {"V1": check["V1"], "V2": check["V2"], "V3": check["V3"]}
    v3 = check["V3"]
    if check["V2"]["outcome"] == "failed":
        status, kind, ident, version = (VerificationStatus.FAILED, VerifierKind.CODE,
                                        _CODE_VERIFIER, _CODE_VERIFIER_VERSION)  # fmt: skip
    elif v3 is None:
        status, kind, ident, version = (VerificationStatus.LOCATOR_VERIFIED, VerifierKind.CODE,
                                        _CODE_VERIFIER, _CODE_VERIFIER_VERSION)  # fmt: skip
    else:
        status = (
            VerificationStatus.SUPPORT_VERIFIED
            if v3["outcome"] == "passed"
            else VerificationStatus.FAILED
        )
        kind, ident, version = (VerifierKind.MODEL, str(verifier.get("verifier_id")),
                                str(verifier.get("version")))  # fmt: skip
    return {"status": status, "kind": kind, "id": ident, "version": version, "details": details}


@dataclass
class _Persister:
    """Writes one verified extraction as canonical records, inside one transaction."""

    uow: UnitOfWork
    job: IngestionJob
    run: ExtractionRun
    parse_run: ParseRun
    document: ParsedDocument
    extraction: PaperExtraction
    record: Mapping[str, Any]
    now: datetime
    spans: dict[str, EvidenceSpan] = field(default_factory=dict)
    entities: dict[tuple[EntityType, str], UUID] = field(default_factory=dict)
    report: dict[str, Any] = field(default_factory=dict)

    def execute(self) -> dict[str, Any]:
        sections = self.uow.library.list_sections(self.parse_run.id)
        self._section_ids = {s.ordinal: s.id for s in sections}
        # Stored in the document's order, and identifiers are time-ordered: zip pairs them.
        tables = self.uow.library.list_tables(self.parse_run.id)
        self._table_ids = {
            parsed.ordinal: stored.id
            for parsed, stored in zip(self.document.tables, tables, strict=False)
        }
        self._items = {(i["kind"], i["index"]): i for i in self.record["items"]}
        self._verifier = self.record.get("verifier") or {}
        self._locator = QuoteLocator(self.document)
        self.report = {"ambiguous_entities": [], "unresolved": [], "machine_verified_count": 0}

        self._persist_entities()
        questions = self._persist_questions()
        claims = self._persist_claims()
        results = self._persist_results()
        self.uow.library.add_spans(list(self.spans.values()))  # spans first in the statement order
        self._flush()
        self.report.update(
            span_count=len(self.spans),
            entity_count=len(set(self.entities.values())),
            research_question_count=questions,
            claim_count=claims,
            result_count=results,
        )
        return self.report

    # Rows that reference spans are inserted after the spans; collect them until then.
    _pending: list[Callable[[], None]] = field(default_factory=list)

    def _later(self, action: Callable[[], None]) -> None:
        self._pending.append(action)

    def _flush(self) -> None:
        for action in self._pending:
            action()
        self._pending.clear()

    # ------------------------------------------------------------------- spans
    def _span(self, check: Mapping[str, Any]) -> EvidenceSpan:
        key = check["key"]
        if key in self.spans:
            return self.spans[key]
        kind = SpanKind(check["span_kind"])
        if kind is SpanKind.TABLE_CELL:
            table = self.document.table(check["table_ordinal"])
            table_id = self._table_ids.get(check["table_ordinal"])
            if table is None or table_id is None:
                raise IngestionFailure(FailureClass.INTERNAL_ERROR, "a cited table is missing")
            box = check.get("cell_box")
            boxes = (
                [BoundingBox(check["page_start"], *box)]
                if box and box[2] > box[0] and box[3] > box[1]
                else []
            )
            span = EvidenceSpan.create(
                parse_run=self.parse_run, span_kind=kind, page_start=check["page_start"],
                page_end=check["page_end"], exact_text=check["text"], table_id=table_id,
                cell_refs=[CellRef(check["cell"]["row"], check["cell"]["column"])],
                bounding_boxes=boxes, section_id=self._section_for(table.caption_start),
                page_count=self.parse_run.page_count, created_at=self.now, created_by=None,
            )  # fmt: skip
        else:
            boxes = [
                BoundingBox.from_json(b) for b in check["boxes"]
                if b["x1"] > b["x0"] and b["y1"] > b["y0"]
            ]  # fmt: skip
            span = EvidenceSpan.create(
                parse_run=self.parse_run, span_kind=kind, page_start=check["page_start"],
                page_end=check["page_end"], exact_text=check["text"],
                char_start=check["char_start"], char_end=check["char_end"],
                bounding_boxes=boxes, section_id=self._section_for(check["char_start"]),
                page_count=self.parse_run.page_count, created_at=self.now, created_by=None,
            )  # fmt: skip
        self.spans[key] = span
        return span

    def _section_for(self, offset: int | None) -> UUID | None:
        if offset is None:
            return None
        section = self.document.section_at(offset)
        return self._section_ids.get(section.ordinal) if section else None

    def _links(self, owner_id: UUID, kind: str, index: int) -> list[EvidenceLink]:
        item = self._items.get((kind, index))
        if item is None:
            return []
        links: list[EvidenceLink] = []
        for check in item["checks"]:
            span = self._span(check)
            state = _link_state(check, self._verifier)
            links.append(
                EvidenceLink(
                    id=new_id(),
                    tenant_id=self.job.tenant_id,
                    workspace_id=self.job.workspace_id,
                    owner_id=owner_id,
                    evidence_span_id=span.id,
                    evidence_role=EvidenceRole.SUPPORT,
                    verification_status=state["status"],
                    verification_details={**state["details"], "checked_at": self.now.isoformat()},
                    verifier_kind=state["kind"],
                    verifier_id=state["id"],
                    verifier_version=state["version"],
                    verifier_score=None,
                    checked_at=self.now,
                    created_at=self.now,
                    created_by=None,
                )
            )
        if not links:
            self.report["unresolved"].append(
                {"kind": kind, "index": index, "statement": item["statement"][:200],
                 "unlocated": item["unlocated"][:3]}
            )  # fmt: skip
        return links

    # ---------------------------------------------------------------- entities
    def _find(self, entity_type: EntityType, names: list[str]) -> list[Entity]:
        found: dict[UUID, Entity] = {}
        for name in names:
            key = name_key(name)
            if key:
                for entity in self.uow.extraction.find_entities(
                    self.job.workspace_id, entity_type, key
                ):
                    found[entity.id] = entity
        return list(found.values())

    def _resolve(
        self, name: str, entity_type: EntityType, aliases: list[str], *, create: bool
    ) -> tuple[UUID, float] | None:
        key = (entity_type, name_key(name))
        if key in self.entities:
            return self.entities[key], 1.0
        candidates = self._find(entity_type, [name, *aliases])
        if len(candidates) > 1:
            self.report["ambiguous_entities"].append(
                {"name": name, "entity_type": entity_type.value,
                 "candidates": [str(c.id) for c in candidates]}
            )  # fmt: skip
            return None
        if candidates:
            entity = candidates[0]
            score = 1.0 if entity.canonical_name == name else 0.9
        elif create:
            entity = Entity(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                entity_type=entity_type, canonical_name=name.strip()[:300], description=None,
                status=EntityStatus.ACTIVE, merged_into_id=None, created_at=self.now,
                created_by=None,
            )  # fmt: skip
            self.uow.extraction.add_entity(entity)
            for alias in dict.fromkeys(a.strip() for a in aliases):
                if alias and name_key(alias) != name_key(name):
                    self.uow.extraction.add_alias(
                        EntityAlias(
                            id=new_id(), tenant_id=entity.tenant_id,
                            workspace_id=entity.workspace_id, entity_id=entity.id,
                            alias_text=alias[:300], alias_kind=AliasKind.OTHER,
                            evidence_span_id=None, created_at=self.now, created_by=None,
                        )
                    )  # fmt: skip
            score = 1.0
        else:
            return None
        self.entities[key] = entity.id
        for alias in aliases:
            self.entities.setdefault((entity_type, name_key(alias)), entity.id)
        return entity.id, score

    def _persist_entities(self) -> None:
        for index, extracted in enumerate(self.extraction.entities):
            item = self._items.get(("entity", index))
            if not item or not item["checks"]:
                self.report["unresolved"].append(
                    {"kind": "entity", "index": index, "statement": extracted.name,
                     "unlocated": [{"reason": "not_found"}]}
                )  # fmt: skip
                continue
            resolved = self._resolve(
                extracted.name,
                EntityType(extracted.entity_type),
                list(extracted.aliases),
                create=True,
            )
            if resolved is None:
                continue
            entity_id, score = resolved
            span = self._span(item["checks"][0])
            mention = EntityMentionRecord(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                entity_id=entity_id, evidence_span_id=span.id,
                surface_text=extracted.name[:300], resolution_score=Decimal(str(score)),
                extraction_run_id=self.run.id, created_at=self.now, created_by=None,
            )  # fmt: skip
            self._later(partial(self.uow.extraction.add_mention, mention))

    # --------------------------------------------------------------- questions
    def _persist_questions(self) -> int:
        count = 0
        for index, extracted in enumerate(self.extraction.research_questions):
            text = normalize_text(extracted.text)
            if not text:
                continue
            question = ResearchQuestion(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                paper_version_id=self.job.paper_version_id, question_text=text,
                question_kind=QuestionKind(extracted.kind), extraction_run_id=self.run.id,
                origin=Origin.EXTRACTED, review_status=ReviewStatus.PROPOSED,
                superseded_by_id=None, created_at=self.now, created_by=None,
            )  # fmt: skip
            links = self._links(question.id, "research_question", index)

            def write(q: ResearchQuestion = question, ls: list[EvidenceLink] = links) -> None:
                self.uow.extraction.add_research_question(q)
                self.uow.extraction.add_links("research_question_evidence", ls)
                if _accepted(ls):
                    self.uow.extraction.set_review_status(
                        "research_questions", q.id, ReviewStatus.MACHINE_VERIFIED
                    )
                    self.report["machine_verified_count"] += 1

            self._later(write)
            count += 1
        return count

    # ------------------------------------------------------------------ claims
    def _persist_claims(self) -> int:
        count = 0
        for index, extracted in enumerate(self.extraction.claims):
            condition_set = self._claim_conditions(extracted.conditions)
            try:
                claim = Claim.create_extracted(
                    tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                    paper_version_id=self.job.paper_version_id, extraction_run_id=self.run.id,
                    claim_type=ClaimType(extracted.claim_type),
                    proposition=normalize_text(extracted.proposition),
                    epistemic_status=EpistemicStatus(extracted.epistemic_status),
                    qualifiers=extracted.qualifiers,
                    condition_set_id=condition_set[0].id if condition_set else None,
                    created_at=self.now,
                )  # fmt: skip
            except InvalidInputError:
                self.report["unresolved"].append(
                    {"kind": "claim", "index": index, "statement": extracted.proposition[:200],
                     "unlocated": [{"reason": "invalid_claim"}]}
                )  # fmt: skip
                continue
            links = self._links(claim.id, "claim", index)
            mentioned = [
                resolved[0]
                for mention in extracted.entities
                if (resolved := self._resolve(mention.name, EntityType(mention.entity_type), [],
                                              create=False)) is not None
            ]  # fmt: skip
            self._later(partial(self._write_claim, claim, links, condition_set, mentioned))
            count += 1
        return count

    def _write_claim(
        self,
        claim: Claim,
        links: list[EvidenceLink],
        condition_set: tuple[ConditionSet, list[Condition]] | None,
        entity_ids: list[UUID],
    ) -> None:
        if condition_set is not None:
            self.uow.extraction.add_condition_set(*condition_set)
        self.uow.claims.add_claim(claim)
        evidence = [
            ClaimEvidence(
                id=link.id, tenant_id=link.tenant_id, workspace_id=link.workspace_id,
                claim_id=claim.id, evidence_span_id=link.evidence_span_id,
                evidence_role=link.evidence_role, verification_status=link.verification_status,
                verification_details=link.verification_details, verifier_kind=link.verifier_kind,
                verifier_id=link.verifier_id, verifier_version=link.verifier_version,
                checked_at=link.checked_at, created_at=link.created_at, created_by=None,
            )
            for link in links
        ]  # fmt: skip
        for link in evidence:
            self.uow.claims.add_evidence(link)
        for entity_id in dict.fromkeys(entity_ids):
            self.uow.extraction.link_claim_entity(claim, entity_id, "mention")
        self.uow.claims.add_snapshot(claim, "extracted", claim_snapshot(claim, evidence), None)
        if _accepted(links):
            updated = self.uow.claims.update_review_status(claim, ReviewStatus.MACHINE_VERIFIED)
            if updated is None:  # pragma: no cover - inserted in this transaction
                raise IngestionFailure(FailureClass.INTERNAL_ERROR, "claim changed while saving")
            self.uow.claims.add_review(
                ClaimReview(
                    id=new_id(), tenant_id=claim.tenant_id, workspace_id=claim.workspace_id,
                    claim_id=claim.id, reviewer_id=None, from_status=ReviewStatus.PROPOSED,
                    to_status=ReviewStatus.MACHINE_VERIFIED,
                    reason="Evidence Policy §5: V1, V2 and V3 passed",
                    actor=ActorKind.SYSTEM, created_at=self.now, created_by=None,
                )
            )  # fmt: skip
            self.uow.claims.add_snapshot(
                updated, "review:machine_verified", claim_snapshot(updated, evidence), None
            )
            self.report["machine_verified_count"] += 1

    def _claim_conditions(
        self, extracted: list[Any]
    ) -> tuple[ConditionSet, list[Condition]] | None:
        if not extracted:
            return None
        condition_set = ConditionSet(
            id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
            project_id=None, label=None, created_at=self.now, created_by=None,
        )  # fmt: skip
        conditions: dict[str, Condition] = {}
        for item in extracted:
            key = _condition_key(item.key)
            if key in conditions or not item.value.strip():
                continue
            span_id: UUID | None = None
            if item.quote is not None:
                match = self._locator.locate(item.quote.text, page_hint=item.quote.page)
                if match is not None:
                    span_id = self._span(_text_check(match)).id
            conditions[key] = Condition(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                condition_set_id=condition_set.id, key=key, value_text=item.value.strip()[:500],
                unit=None,
                value_source=ConditionValueSource.STATED if span_id else
                ConditionValueSource.INFERRED,
                evidence_span_id=span_id,
                inference_basis=None if span_id else
                f"proposed by extraction run {self.run.id}; its quotation was not found",
                created_at=self.now, created_by=None,
            )  # fmt: skip
        return condition_set, list(conditions.values())

    # ----------------------------------------------------------------- results
    def _persist_results(self) -> int:
        experiments: dict[str, Experiment] = {}
        count = 0
        for index, extracted in enumerate(self.extraction.results):
            metric = self._resolve(extracted.metric, EntityType.METRIC, [], create=True)
            if metric is None:
                self.report["unresolved"].append(
                    {"kind": "result", "index": index, "statement": extracted.metric,
                     "unlocated": [{"reason": "ambiguous_metric"}]}
                )  # fmt: skip
                continue
            label = normalize_text(extracted.experiment)[:300] or "Unlabelled experiment"
            if label not in experiments:
                experiments[label] = self._experiment(label, extracted.dataset, extracted.split)
            experiment = experiments[label]
            subject = (
                self._resolve(extracted.method, EntityType.METHOD, [], create=False)
                if extracted.method else None
            )  # fmt: skip
            result = Result(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                experiment_id=experiment.id, paper_version_id=self.job.paper_version_id,
                subject_entity_id=subject[0] if subject else None, metric_entity_id=metric[0],
                value_text=extracted.value_text.strip()[:200],
                value_numeric=first_number(extracted.value_text), unit=extracted.unit,
                direction=MetricDirection(extracted.direction),
                value_origin=ValueOrigin(extracted.value_origin), condition_overrides_id=None,
                value_matches_evidence=None, extraction_run_id=self.run.id,
                origin=Origin.EXTRACTED, review_status=ReviewStatus.PROPOSED,
                superseded_by_id=None, created_at=self.now, created_by=None,
            )  # fmt: skip
            links = self._links(result.id, "result", index)
            item = self._items.get(("result", index))
            if item and item["checks"]:
                result = replace(result, value_matches_evidence=any(
                    c["V2"]["outcome"] != "failed" for c in item["checks"]))  # fmt: skip
            self._later(partial(self._write_result, result, links))
            count += 1
        return count

    def _write_result(self, result: Result, links: list[EvidenceLink]) -> None:
        self.uow.extraction.add_result(result)
        self.uow.extraction.add_links("result_evidence", links)
        # Policy rule 4: a result of unclear origin always goes to a person.
        if _accepted(links) and result.value_origin is not ValueOrigin.UNCLEAR:
            self.uow.extraction.set_review_status(
                "results", result.id, ReviewStatus.MACHINE_VERIFIED
            )
            self.report["machine_verified_count"] += 1

    def _experiment(self, label: str, dataset: str | None, split: str | None) -> Experiment:
        condition_set = ConditionSet(
            id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
            project_id=None, label=label[:200], created_at=self.now, created_by=None,
        )  # fmt: skip
        basis = f"named by extraction run {self.run.id} for the reported results"
        conditions = [
            Condition(
                id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
                condition_set_id=condition_set.id, key=key, value_text=value, unit=None,
                value_source=ConditionValueSource.INFERRED if value
                else ConditionValueSource.NOT_REPORTED,
                evidence_span_id=None, inference_basis=basis if value else None,
                created_at=self.now, created_by=None,
            )
            # Decision OQ-5: these keys are always recorded, as not reported when unknown.
            for key, value in (("dataset", dataset), ("split", split),
                               ("metric_implementation", None))
        ]  # fmt: skip
        experiment = Experiment(
            id=new_id(), tenant_id=self.job.tenant_id, workspace_id=self.job.workspace_id,
            paper_version_id=self.job.paper_version_id, label=label,
            description=None, condition_set_id=condition_set.id, extraction_run_id=self.run.id,
            origin=Origin.EXTRACTED, review_status=ReviewStatus.PROPOSED, superseded_by_id=None,
            created_at=self.now, created_by=None,
        )  # fmt: skip

        def write() -> None:
            self.uow.extraction.add_condition_set(condition_set, conditions)
            self.uow.extraction.add_experiment(experiment)

        self._later(write)
        return experiment


def _accepted(links: list[EvidenceLink]) -> bool:
    return any(link.verification_status is VerificationStatus.SUPPORT_VERIFIED for link in links)


def _condition_key(raw: str) -> str:
    key = raw.strip().lower().replace("-", "_").replace(" ", "_")
    custom = key.startswith("custom:")
    body = "".join(c for c in key.removeprefix("custom:") if c in _CONDITION_KEY_CHARS)
    if not body or not body[0].isalpha():
        body = f"k{body}"
    known = {"dataset", "split", "metric_implementation", "resolution", "frames_conditioned",
             "frames_predicted", "sample_count", "model_size", "training_steps"}  # fmt: skip
    return body if body in known and not custom else f"custom:{body}"


def _text_check(match: Any) -> dict[str, Any]:
    return {
        "key": f"text:{match.char_start}:{match.char_end}",
        "span_kind": SpanKind.TEXT.value,
        "text": match.exact_text,
        "page_start": match.page_start,
        "page_end": match.page_end,
        "char_start": match.char_start,
        "char_end": match.char_end,
        "boxes": [b.as_json() for b in match.bounding_boxes],
    }
