from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status

from app.api import schemas
from app.api.dependencies import IngestionDep, PrincipalDep, SettingsDep
from app.api.errors import ERROR_RESPONSES, UPLOAD_ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET, Storable, unstorable
from app.application.ingestion.service import UploadPaper
from app.core.metrics import count_refused
from app.domain.common.errors import PayloadTooLargeError
from app.domain.ingestion.models import IngestionJob
from app.domain.vocabulary import IngestionState, PaperIdentifierScheme, VersionKind

router = APIRouter(
    route_class=GuardedRoute,
    prefix="/workspaces/{workspace_id}",
    tags=["ingestion"],
    responses=ERROR_RESPONSES,
)

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]
_CHUNK = 1024 * 1024


def job_out(job: IngestionJob) -> schemas.IngestionJob:
    return schemas.IngestionJob.model_validate(job)


def _read_limited(upload: UploadFile, limit: int) -> bytes:
    """Read the upload, refusing it as soon as it exceeds the limit."""
    chunks: list[bytes] = []
    size = 0
    while chunk := upload.file.read(_CHUNK):
        size += len(chunk)
        if size > limit:
            count_refused("body_too_large")
            raise PayloadTooLargeError(f"the file is larger than the limit of {limit} bytes")
        chunks.append(chunk)
    return b"".join(chunks)


@router.post(
    "/uploads",
    operation_id="uploadPaper",
    # One file and the fields below. Without this, a body of a thousand small files would make
    # a thousand temporary ones.
    form_limits={"max_files": 1, "max_fields": 10, "max_part_size": 16 * 1024},
    status_code=status.HTTP_201_CREATED,
    responses={
        **UPLOAD_ERROR_RESPONSES,
        200: {"model": schemas.Upload, "description": "The same file was uploaded before"},
    },
)
def upload_paper(
    workspace_id: UUID,
    file: Annotated[UploadFile, File(description="The paper as a PDF")],
    response: Response,
    principal: PrincipalDep,
    ingestion: IngestionDep,
    settings: SettingsDep,
    title: Annotated[str | None, Form(max_length=500), Storable] = None,
    version_label: Annotated[str, Form(min_length=1, max_length=200), Storable] = "v1",
    version_kind: Annotated[VersionKind, Form()] = VersionKind.UNKNOWN,
    doi: Annotated[str | None, Form(max_length=300), Storable] = None,
    arxiv_id: Annotated[str | None, Form(max_length=100), Storable] = None,
    origin_url: Annotated[str | None, Form(max_length=2000), Storable] = None,
) -> schemas.Upload:
    """Store a PDF and queue it for ingestion.

    The same bytes uploaded again return the existing version and its latest job. Without a
    title, the title is taken from the document once it has been parsed.
    """
    data = _read_limited(file, settings.upload_max_bytes)
    identifiers = [
        (scheme, value.strip())
        for scheme, value in ((PaperIdentifierScheme.DOI, doi),
                              (PaperIdentifierScheme.ARXIV_ID, arxiv_id))
        if value and value.strip()
    ]  # fmt: skip
    record = ingestion.upload(
        principal,
        workspace_id,
        UploadPaper(
            data=data,
            filename=None if unstorable(file.filename or "") else file.filename,
            title=title,
            identifiers=identifiers,
            version_label=version_label,
            version_kind=version_kind,
            origin_url=origin_url,
        ),
    )
    if not record.created:
        response.status_code = status.HTTP_200_OK
    version = schemas.PaperVersion.model_validate(record.version)
    if record.asset is not None:
        version.primary_asset = schemas.DocumentAsset.model_validate(record.asset)
    return schemas.Upload(
        paper_id=record.paper_id,
        version=version,
        job=job_out(record.job) if record.job else None,
        created=record.created,
    )


@router.post(
    "/paper-versions/{version_id}/ingestion-jobs",
    operation_id="reingestPaperVersion",
    status_code=status.HTTP_201_CREATED,
)
def reingest_paper_version(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, ingestion: IngestionDep
) -> schemas.IngestionJob:
    """Run ingestion again. Stages whose inputs are unchanged reuse what they produced."""
    return job_out(ingestion.reingest(principal, workspace_id, version_id))


@router.get("/ingestion-jobs", operation_id="listIngestionJobs")
def list_ingestion_jobs(
    workspace_id: UUID,
    principal: PrincipalDep,
    ingestion: IngestionDep,
    state: IngestionState | None = None,
    paper_version_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.IngestionJobList:
    jobs = ingestion.list_jobs(
        principal,
        workspace_id,
        state=state,
        paper_version_id=paper_version_id,
        limit=limit,
        offset=offset,
    )
    return schemas.IngestionJobList(items=[job_out(job) for job in jobs])


@router.get("/ingestion-jobs/{job_id}", operation_id="getIngestionJob")
def get_ingestion_job(
    workspace_id: UUID, job_id: UUID, principal: PrincipalDep, ingestion: IngestionDep
) -> schemas.IngestionJob:
    return job_out(ingestion.get_job(principal, workspace_id, job_id))


@router.post("/ingestion-jobs/{job_id}/retry", operation_id="retryIngestionJob")
def retry_ingestion_job(
    workspace_id: UUID, job_id: UUID, principal: PrincipalDep, ingestion: IngestionDep
) -> schemas.IngestionJob:
    """Try a failed job again from the stage that failed."""
    return job_out(ingestion.retry(principal, workspace_id, job_id))


@router.post("/ingestion-jobs/{job_id}/approve", operation_id="approveIngestionJob")
def approve_ingestion_job(
    workspace_id: UUID, job_id: UUID, principal: PrincipalDep, ingestion: IngestionDep
) -> schemas.IngestionJob:
    """Let a job that stopped for review store its items. Needs the review permission."""
    return job_out(ingestion.approve(principal, workspace_id, job_id))


@router.post("/ingestion-jobs/{job_id}/cancel", operation_id="cancelIngestionJob")
def cancel_ingestion_job(
    workspace_id: UUID, job_id: UUID, principal: PrincipalDep, ingestion: IngestionDep
) -> schemas.IngestionJob:
    return job_out(ingestion.cancel(principal, workspace_id, job_id))
