from collections.abc import Sequence
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api import schemas
from app.api.dependencies import LibraryDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.application.library.service import (
    MAX_DESCRIBED_VERSIONS,
    CreateSpan,
    RegisterPaper,
    RegisterParseRun,
    RegisterVersion,
    VersionRecord,
)
from app.domain.library import models
from app.domain.library.identifiers import PaperIdentifier

router = APIRouter(
    route_class=GuardedRoute,
    prefix="/workspaces/{workspace_id}",
    tags=["library"],
    responses=ERROR_RESPONSES,
)

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]


def paper_out(paper: models.Paper, identifiers: Sequence[PaperIdentifier]) -> schemas.Paper:
    return schemas.Paper(
        id=paper.id,
        workspace_id=paper.workspace_id,
        title=paper.title,
        publication_type=paper.publication_type,
        venue=paper.venue,
        year=paper.year,
        retraction_status=paper.retraction_status,
        license=paper.license,
        access_basis=paper.access_basis,
        redistribution_allowed=paper.redistribution_allowed,
        identifiers=[schemas.PaperIdentifier.model_validate(item) for item in identifiers],
        created_at=paper.created_at,
    )


def _version_out(record: VersionRecord) -> schemas.PaperVersion:
    version = schemas.PaperVersion.model_validate(record.version)
    if record.primary_asset is not None:
        version.primary_asset = schemas.DocumentAsset.model_validate(record.primary_asset)
    return version


# -------------------------------------------------------------------------- papers
@router.post(
    "/papers",
    operation_id="registerPaper",
    status_code=status.HTTP_201_CREATED,
    responses={200: {"model": schemas.Paper, "description": "The paper was already registered"}},
)
def register_paper(
    workspace_id: UUID,
    body: schemas.PaperCreate,
    response: Response,
    principal: PrincipalDep,
    library: LibraryDep,
) -> schemas.Paper:
    """Register a publication. A paper with one of the same identifiers is returned as is."""
    record = library.register_paper(
        principal,
        workspace_id,
        RegisterPaper(
            title=body.title,
            publication_type=body.publication_type,
            venue=body.venue,
            year=body.year,
            license=body.license,
            access_basis=body.access_basis,
            redistribution_allowed=body.redistribution_allowed,
            identifiers=[(item.scheme, item.value) for item in body.identifiers],
        ),
    )
    if not record.created:
        response.status_code = status.HTTP_200_OK
    return paper_out(record.paper, record.identifiers)


@router.get("/papers", operation_id="listPapers")
def list_papers(
    workspace_id: UUID,
    principal: PrincipalDep,
    library: LibraryDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.PaperList:
    records = library.list_papers(principal, workspace_id, limit=limit, offset=offset)
    return schemas.PaperList(
        items=[paper_out(record.paper, record.identifiers) for record in records]
    )


@router.get("/papers/{paper_id}", operation_id="getPaper")
def get_paper(
    workspace_id: UUID, paper_id: UUID, principal: PrincipalDep, library: LibraryDep
) -> schemas.Paper:
    record = library.get_paper(principal, workspace_id, paper_id)
    return paper_out(record.paper, record.identifiers)


# ------------------------------------------------------------------------ versions
@router.post(
    "/papers/{paper_id}/versions",
    operation_id="registerPaperVersion",
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": schemas.PaperVersion, "description": "These bytes were already registered"}
    },
)
def register_paper_version(
    workspace_id: UUID,
    paper_id: UUID,
    body: schemas.PaperVersionCreate,
    response: Response,
    principal: PrincipalDep,
    library: LibraryDep,
) -> schemas.PaperVersion:
    """Register a revision, identified by the SHA-256 of its primary file."""
    record = library.register_version(
        principal,
        workspace_id,
        paper_id,
        RegisterVersion(
            version_label=body.version_label,
            source=body.source,
            sha256=body.sha256,
            byte_size=body.byte_size,
            media_type=body.media_type,
            version_kind=body.version_kind,
            released_at=body.released_at,
            supersedes_version_id=body.supersedes_version_id,
            page_count=body.page_count,
            origin_url=body.origin_url,
            asset_kind=body.asset_kind,
        ),
    )
    if not record.created:
        response.status_code = status.HTTP_200_OK
    return _version_out(record)


@router.get("/papers/{paper_id}/versions", operation_id="listPaperVersions")
def list_paper_versions(
    workspace_id: UUID, paper_id: UUID, principal: PrincipalDep, library: LibraryDep
) -> schemas.PaperVersionList:
    versions = library.list_versions(principal, workspace_id, paper_id)
    return schemas.PaperVersionList(
        items=[schemas.PaperVersion.model_validate(version) for version in versions]
    )


@router.get("/paper-versions", operation_id="describePaperVersions")
def describe_paper_versions(
    workspace_id: UUID,
    principal: PrincipalDep,
    library: LibraryDep,
    ids: Annotated[list[UUID], Query(max_length=MAX_DESCRIBED_VERSIONS)],
) -> schemas.PaperVersionSummaryList:
    """The title and label of each listed version (``?ids=…&ids=…``).

    For naming the paper next to records that only carry a version, such as claims and
    ingestion jobs. Identifiers that are not versions in this workspace are left out.
    """
    found = library.describe_versions(principal, workspace_id, ids)
    return schemas.PaperVersionSummaryList(
        items=[
            schemas.PaperVersionSummary(
                id=version.id,
                paper_id=paper.id,
                paper_title=paper.title,
                version_label=version.version_label,
                version_kind=version.version_kind,
                retraction_status=paper.retraction_status,
                created_at=version.created_at,
            )
            for version, paper in found
        ]
    )


@router.get("/paper-versions/{version_id}", operation_id="getPaperVersion")
def get_paper_version(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, library: LibraryDep
) -> schemas.PaperVersion:
    return _version_out(library.get_version(principal, workspace_id, version_id))


# ---------------------------------------------------------------------- parse runs
@router.post(
    "/paper-versions/{version_id}/parse-runs",
    operation_id="registerParseRun",
    status_code=status.HTTP_201_CREATED,
)
def register_parse_run(
    workspace_id: UUID,
    version_id: UUID,
    body: schemas.ParseRunCreate,
    principal: PrincipalDep,
    library: LibraryDep,
) -> schemas.ParseRun:
    parse_run = library.register_parse_run(
        principal,
        workspace_id,
        version_id,
        RegisterParseRun(
            parser_name=body.parser_name,
            parser_version=body.parser_version,
            status=body.status,
            parser_config_hash=body.parser_config_hash,
            output_hash=body.output_hash,
        ),
    )
    return schemas.ParseRun.model_validate(parse_run)


# --------------------------------------------------------------------------- spans
@router.post(
    "/parse-runs/{parse_run_id}/spans",
    operation_id="createEvidenceSpan",
    status_code=status.HTTP_201_CREATED,
)
def create_evidence_span(
    workspace_id: UUID,
    parse_run_id: UUID,
    body: schemas.EvidenceSpanCreate,
    principal: PrincipalDep,
    library: LibraryDep,
) -> schemas.EvidenceSpan:
    """Record an exact location in a paper version. Spans are immutable once created."""
    span = library.create_span(
        principal,
        workspace_id,
        parse_run_id,
        CreateSpan(
            span_kind=body.span_kind,
            page_start=body.page_start,
            page_end=body.page_end,
            exact_text=body.exact_text,
            char_start=body.char_start,
            char_end=body.char_end,
            table_id=body.table_id,
            cell_refs=(
                [models.CellRef(cell.row, cell.column) for cell in body.cell_refs]
                if body.cell_refs
                else None
            ),
            bounding_boxes=[
                models.BoundingBox(box.page, box.x0, box.y0, box.x1, box.y1)
                for box in body.bounding_boxes
            ],
            section_id=body.section_id,
        ),
    )
    return schemas.EvidenceSpan.model_validate(span)


@router.get("/paper-versions/{version_id}/spans", operation_id="listEvidenceSpans")
def list_evidence_spans(
    workspace_id: UUID,
    version_id: UUID,
    principal: PrincipalDep,
    library: LibraryDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.EvidenceSpanList:
    spans = library.list_spans(principal, workspace_id, version_id, limit=limit, offset=offset)
    return schemas.EvidenceSpanList(
        items=[schemas.EvidenceSpan.model_validate(span) for span in spans]
    )


@router.get("/spans/{span_id}", operation_id="getEvidenceSpan")
def get_evidence_span(
    workspace_id: UUID, span_id: UUID, principal: PrincipalDep, library: LibraryDep
) -> schemas.EvidenceSpan:
    return schemas.EvidenceSpan.model_validate(library.get_span(principal, workspace_id, span_id))
