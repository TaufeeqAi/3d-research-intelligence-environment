"""Uploads and the control of ingestion jobs: what a person does to start, retry, approve or stop
the pipeline. The pipeline itself runs in the worker (``pipeline.py``)."""

import contextlib
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from datetime import date
from pathlib import PurePath
from typing import Self
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.ports import BlobStore, UnitOfWork, UnitOfWorkFactory
from app.domain.common.characters import printable_text
from app.domain.common.errors import (
    ConflictError,
    DomainError,
    InvalidInputError,
    NotFoundError,
    PayloadTooLargeError,
    UnavailableError,
)
from app.domain.common.ids import new_id
from app.domain.documents.parsed import sha256_hex
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.ingestion.models import IngestionJob
from app.domain.library.identifiers import normalize_identifier
from app.domain.library.models import DocumentAsset, Paper, PaperVersion, storage_key_for
from app.domain.vocabulary import (
    AccessBasis,
    AssetKind,
    IngestionState,
    PaperIdentifierScheme,
    PublicationType,
    RetractionStatus,
    RunStatus,
    VersionKind,
    VersionSource,
)

type StoreFactory = Callable[[UUID], BlobStore]

PDF_MEDIA_TYPE = "application/pdf"
DEFAULT_MAX_UPLOAD_BYTES = 50 * 1024 * 1024


@dataclass(frozen=True, slots=True)
class UploadPaper:
    data: bytes
    filename: str | None = None
    # When omitted the title comes from the document, with the file name as a placeholder.
    title: str | None = None
    identifiers: Sequence[tuple[PaperIdentifierScheme, str]] = ()
    version_label: str = "v1"
    version_kind: VersionKind = VersionKind.UNKNOWN
    source: VersionSource = VersionSource.USER_UPLOAD
    access_basis: AccessBasis = AccessBasis.UNKNOWN
    origin_url: str | None = None
    # The year the paper was published. A paper already in the library takes it only when
    # it has no year yet: what a person entered is never replaced.
    year: int | None = None
    # The day this revision was released.
    released_at: date | None = None


@dataclass(frozen=True, slots=True)
class ReingestOutcome:
    """What happened to one paper when a whole workspace was ingested again."""

    paper_id: UUID
    paper_title: str
    version_id: UUID
    job: IngestionJob | None
    # Why no job was queued, when none was (the version is already being ingested).
    skipped_reason: str | None = None


@dataclass(frozen=True, slots=True)
class UploadRecord:
    paper_id: UUID
    version: PaperVersion
    asset: DocumentAsset | None
    job: IngestionJob | None
    # False when the same bytes were already in the workspace; nothing new was stored.
    created: bool


class _StoredFile:
    """A file that was stored before the records that point at it, and is removed again when
    they are refused. Otherwise anybody could fill the storage with uploads that fail."""

    def __init__(self, store: BlobStore, key: str) -> None:
        self._store = store
        self._key = key
        self.needed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, kind: type[BaseException] | None, *_: object) -> None:
        # Only a refusal is certain to have left no records. After another error, such as a
        # connection lost during the commit, they may be there.
        if self.needed and not (kind is not None and issubclass(kind, DomainError)):
            return
        # The upload has its answer already, and a file too many harms nobody.
        with contextlib.suppress(UnavailableError):
            self._store.delete(self._key)


class IngestionService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        stores: StoreFactory,
        *,
        max_upload_bytes: int = DEFAULT_MAX_UPLOAD_BYTES,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._stores = stores
        self._max_upload_bytes = max_upload_bytes
        self._clock = clock

    # --------------------------------------------------------------------- uploads
    def upload(
        self, principal: Principal, workspace_id: UUID, command: UploadPaper
    ) -> UploadRecord:
        """Store a PDF and queue it for ingestion. Idempotent on the file's bytes.

        The bytes are written to object storage before the records that point at them, so a
        committed asset always has its file. When the records are refused, the file is removed
        again. A process that dies in between, or a database that is lost during the commit, can
        leave an unreferenced object behind, never a record without its object.
        """
        data = command.data
        if len(data) > self._max_upload_bytes:
            raise PayloadTooLargeError(
                f"the file is larger than the limit of {self._max_upload_bytes} bytes"
            )
        if not data:
            raise InvalidInputError("the file is empty")
        if b"%PDF-" not in data[:1024]:
            raise InvalidInputError("only PDF files can be ingested")
        label = command.version_label.strip()
        if not label:
            raise InvalidInputError("version_label must not be empty")
        identifiers = list(
            dict.fromkeys(normalize_identifier(scheme, raw) for scheme, raw in command.identifiers)
        )
        title = (command.title or "").strip()
        if command.year is not None and not 1900 <= command.year <= 2200:
            raise InvalidInputError("year must be between 1900 and 2200")
        sha256 = sha256_hex(data)

        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            existing = uow.library.find_version_by_hash(workspace_id, sha256)
            if existing is not None:
                self._fill_year(uow, principal, workspace_id, existing.paper_id, command.year)
                return self._existing(uow, existing)

        asset_id = new_id()
        key = storage_key_for(workspace.tenant_id, workspace.id, asset_id, sha256)
        store = self._stores(workspace.tenant_id)
        store.put(key, data, PDF_MEDIA_TYPE)

        with _StoredFile(store, key) as stored, self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            existing = uow.library.find_version_by_hash(workspace_id, sha256)
            if existing is not None:  # uploaded concurrently by somebody else
                stored.needed = False
                self._fill_year(uow, principal, workspace_id, existing.paper_id, command.year)
                return self._existing(uow, existing)
            now = self._clock()
            matches = uow.library.find_papers_by_identifiers(workspace_id, identifiers)
            if len(matches) > 1:
                raise ConflictError(
                    "these identifiers belong to different papers already in the library"
                )
            if matches:
                paper = uow.library.get_paper(workspace_id, next(iter(matches)))
                assert paper is not None  # noqa: S101 - found by identifier just now
                self._fill_year(uow, principal, workspace_id, paper.id, command.year)
            else:
                paper = Paper(
                    id=new_id(),
                    tenant_id=workspace.tenant_id,
                    workspace_id=workspace.id,
                    title=(title or _placeholder_title(command.filename))[:500],
                    publication_type=PublicationType.OTHER,
                    venue=None,
                    year=command.year,
                    retraction_status=RetractionStatus.NONE,
                    license=None,
                    access_basis=command.access_basis,
                    redistribution_allowed=False,
                    created_at=now,
                    created_by=principal.user_id,
                )
                uow.library.add_paper(paper)
            uow.library.add_identifiers(paper, identifiers)
            version = PaperVersion(
                id=new_id(),
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_id=paper.id,
                version_label=label,
                version_kind=command.version_kind,
                source=command.source,
                released_at=command.released_at,
                supersedes_version_id=None,
                primary_asset_id=asset_id,
                content_hash=sha256,
                created_at=now,
                created_by=principal.user_id,
            )
            asset = DocumentAsset(
                id=asset_id,
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_version_id=version.id,
                asset_kind=AssetKind.PRIMARY_PDF,
                storage_key=key,
                sha256=sha256,
                byte_size=len(data),
                media_type=PDF_MEDIA_TYPE,
                page_count=None,
                origin_url=command.origin_url,
                created_at=now,
                created_by=principal.user_id,
            )
            uow.library.add_version(version, asset)
            job = IngestionJob.create(
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_version_id=version.id,
                asset_id=asset.id,
                # A title typed by a person is never replaced by the parser's guess.
                options={"title_from_document": not title and not matches},
                created_at=now,
                created_by=principal.user_id,
            )
            uow.ingestion.add_job(job)
            uow.activity.record(
                actor=principal,
                action="paper_version.uploaded",
                object_type="paper_version",
                object_id=version.id,
                workspace_id=workspace.id,
                after={
                    "paper_id": str(paper.id),
                    "content_hash": sha256,
                    "byte_size": len(data),
                    "ingestion_job_id": str(job.id),
                },
            )
        return UploadRecord(paper.id, version, asset, job, created=True)

    def reingest(self, principal: Principal, workspace_id: UUID, version_id: UUID) -> IngestionJob:
        """Run the pipeline again over a stored version.

        Stages whose inputs and versions are unchanged reuse their earlier output, so this
        creates no duplicate records; it matters after a parser or extractor upgrade.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            version = uow.library.get_version(workspace_id, version_id)
            if version is None:
                raise NotFoundError("paper version", version_id)
            if version.primary_asset_id is None:  # pragma: no cover - the database forbids it
                raise InvalidInputError("this version has no file to ingest")
            if uow.ingestion.unfinished_job_for_version(version.id) is not None:
                raise ConflictError(
                    "this paper version is already being ingested; wait for that job or cancel it"
                )
            job = IngestionJob.create(
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_version_id=version.id,
                asset_id=version.primary_asset_id,
                options={"title_from_document": False, "reingest": True},
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.ingestion.add_job(job)
            self._record(uow, principal, job, "ingestion_job.created")
        return job

    def reingest_workspace(
        self, principal: Principal, workspace_id: UUID, *, limit: int | None = None
    ) -> list[ReingestOutcome]:
        """Queue the latest version of every paper of the workspace for ingestion again.

        Each version is queued in its own transaction, so one already being ingested is
        reported and skipped without holding up the others. Stages whose inputs and versions
        are unchanged reuse their output; after switching the extractor, only extraction and
        what follows it runs again.
        """
        page = 200
        papers: list[Paper] = []
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            while True:
                batch = uow.library.list_papers(workspace_id, page, len(papers))
                papers.extend(batch)
                if len(batch) < page or (limit is not None and len(papers) >= limit):
                    break
            if limit is not None:
                papers = papers[:limit]
            latest = uow.library.latest_versions(workspace_id, [paper.id for paper in papers])

        outcomes: list[ReingestOutcome] = []
        for paper in papers:
            version = latest.get(paper.id)
            if version is None:  # pragma: no cover - every paper is created with a version
                continue
            try:
                job = self.reingest(principal, workspace_id, version.id)
            except ConflictError as error:
                outcomes.append(
                    ReingestOutcome(paper.id, paper.title, version.id, None, error.detail)
                )
            else:
                outcomes.append(ReingestOutcome(paper.id, paper.title, version.id, job))
        return outcomes

    # ------------------------------------------------------------------------ jobs
    def list_jobs(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        state: IngestionState | None = None,
        paper_version_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[IngestionJob]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return uow.ingestion.list_jobs(
                workspace_id,
                state=state,
                paper_version_id=paper_version_id,
                limit=limit,
                offset=offset,
            )

    def get_job(self, principal: Principal, workspace_id: UUID, job_id: UUID) -> IngestionJob:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return self._job(uow, workspace_id, job_id)

    def retry(self, principal: Principal, workspace_id: UUID, job_id: UUID) -> IngestionJob:
        """Try a failed job again, from the stage that failed."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            job = self._job(uow, workspace_id, job_id)
            event = job.stage_outputs.get("ingested_event_id")
            if event is not None:
                # The paper is stored; what failed is the delivery to the index and the graph.
                uow.ingestion.requeue_event(UUID(event))
            saved = self._save(uow, job.retry_requested(self._clock()))
            self._record(uow, principal, saved, "ingestion_job.retry_requested")
            return saved

    def approve(self, principal: Principal, workspace_id: UUID, job_id: UUID) -> IngestionJob:
        """Let a job that stopped for review persist what it extracted.

        The items still go through the evidence policy one by one; approval only lifts the
        stop that a low share of located items put on the whole document.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            job = self._job(uow, workspace_id, job_id)
            saved = self._save(uow, job.approved(self._clock()))
            self._record(uow, principal, saved, "ingestion_job.approved")
            return saved

    def cancel(self, principal: Principal, workspace_id: UUID, job_id: UUID) -> IngestionJob:
        """Stop a job. A worker holding it notices at its next step and lets go."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            job = self._job(uow, workspace_id, job_id)
            now = self._clock()
            saved = self._save(uow, job.cancelled(now))
            run_id = job.stage_outputs.get("extraction_run_id")
            if run_id is not None and not job.stage_outputs.get("extraction_reused"):
                run = uow.extraction.get_run(workspace_id, UUID(run_id))
                if run is not None and run.status is RunStatus.RUNNING:
                    uow.extraction.finish_run(
                        replace(run, status=RunStatus.CANCELLED, finished_at=now,
                                error={"message": "the ingestion job was cancelled"})
                    )  # fmt: skip
            self._record(uow, principal, saved, "ingestion_job.cancelled")
            return saved

    # --------------------------------------------------------------------- helpers
    @staticmethod
    def _fill_year(
        uow: UnitOfWork,
        principal: Principal,
        workspace_id: UUID,
        paper_id: UUID,
        year: int | None,
    ) -> None:
        """Give a paper that has no year the one the upload names."""
        if year is None or not uow.library.fill_paper_year(workspace_id, paper_id, year):
            return
        uow.activity.record(
            actor=principal,
            action="paper.year_set",
            object_type="paper",
            object_id=paper_id,
            workspace_id=workspace_id,
            before={"year": None},
            after={"year": year},
        )

    def _existing(self, uow: UnitOfWork, version: PaperVersion) -> UploadRecord:
        asset = (
            uow.library.get_asset(version.workspace_id, version.primary_asset_id)
            if version.primary_asset_id
            else None
        )
        jobs = uow.ingestion.list_jobs(
            version.workspace_id, state=None, paper_version_id=version.id, limit=1, offset=0
        )
        return UploadRecord(
            version.paper_id, version, asset, jobs[0] if jobs else None, created=False
        )

    @staticmethod
    def _job(uow: UnitOfWork, workspace_id: UUID, job_id: UUID) -> IngestionJob:
        job = uow.ingestion.get_job(workspace_id, job_id)
        if job is None:
            raise NotFoundError("ingestion job", job_id)
        return job

    @staticmethod
    def _save(uow: UnitOfWork, job: IngestionJob) -> IngestionJob:
        saved = uow.ingestion.save_job(job)
        if saved is None:
            raise ConflictError("the job changed while it was being updated; read it again")
        return saved

    @staticmethod
    def _record(uow: UnitOfWork, principal: Principal, job: IngestionJob, action: str) -> None:
        uow.activity.record(
            actor=principal,
            action=action,
            object_type="ingestion_job",
            object_id=job.id,
            workspace_id=job.workspace_id,
            after={"state": job.state.value, "paper_version_id": str(job.paper_version_id)},
        )


def _placeholder_title(filename: str | None) -> str:
    # The name of a file is whatever the client says, including characters nobody can see.
    stem = PurePath(printable_text(filename)).stem.strip() if filename else ""
    return stem or "Untitled upload"
