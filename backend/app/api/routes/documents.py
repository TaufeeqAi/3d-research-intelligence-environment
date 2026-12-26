from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response

from app.api import schemas
from app.api.dependencies import DocumentsDep, ExtractionDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.api.protection import API_POLICY
from app.application.extraction.service import ProjectResult, ResultRecord
from app.application.ingestion.service import PDF_MEDIA_TYPE
from app.domain.analysis.comparability import Comparability
from app.domain.extraction.models import Entity, EvidenceLink
from app.domain.vocabulary import EntityType

router = APIRouter(
    route_class=GuardedRoute,
    prefix="/workspaces/{workspace_id}",
    tags=["documents"],
    responses=ERROR_RESPONSES,
)

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]


# --------------------------------------------------------------------------- files
@router.get(
    "/assets/{asset_id}/content",
    operation_id="getAssetContent",
    response_class=Response,
    responses={200: {"content": {"application/pdf": {}}, "description": "The stored file"}},
)
def get_asset_content(
    workspace_id: UUID, asset_id: UUID, principal: PrincipalDep, documents: DocumentsDep
) -> Response:
    """The stored file, after checking that it still has its recorded checksum."""
    asset, data = documents.asset_content(principal, workspace_id, asset_id)
    # Somebody chose the recorded type when they registered the file, and somebody else wrote
    # the file. A browser that is given anything but a PDF only saves it, and if it opened the
    # file all the same, nothing in it could run.
    is_pdf = asset.media_type == PDF_MEDIA_TYPE
    return Response(
        content=data,
        media_type=PDF_MEDIA_TYPE if is_pdf else "application/octet-stream",
        headers={
            "Content-Disposition": f'inline; filename="{asset.sha256}.pdf"'
            if is_pdf
            else f'attachment; filename="{asset.sha256}"',
            "Content-Security-Policy": f"{API_POLICY}; sandbox",
            # Not kept on a computer that several people use. The apps keep it in memory.
            "Cache-Control": "private, no-store",
        },
    )


# ---------------------------------------------------------------------- parse runs
@router.get("/paper-versions/{version_id}/parse-runs", operation_id="listParseRuns")
def list_parse_runs(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, documents: DocumentsDep
) -> schemas.ParseRunList:
    runs = documents.list_parse_runs(principal, workspace_id, version_id)
    return schemas.ParseRunList(items=[schemas.ParseRun.model_validate(run) for run in runs])


@router.get("/parse-runs/{parse_run_id}/structure", operation_id="getDocumentStructure")
def get_document_structure(
    workspace_id: UUID, parse_run_id: UUID, principal: PrincipalDep, documents: DocumentsDep
) -> schemas.DocumentStructure:
    """Sections, tables and figures found by a parse run."""
    structure = documents.structure(principal, workspace_id, parse_run_id)
    return schemas.DocumentStructure(
        parse_run=schemas.ParseRun.model_validate(structure.parse_run),
        sections=[schemas.DocumentSection.model_validate(s) for s in structure.sections],
        tables=[schemas.DocumentTable.model_validate(t) for t in structure.tables],
        figures=[schemas.DocumentFigure.model_validate(f) for f in structure.figures],
    )


@router.get("/spans/{span_id}/resolution", operation_id="resolveEvidenceSpan")
def resolve_evidence_span(
    workspace_id: UUID,
    span_id: UUID,
    principal: PrincipalDep,
    documents: DocumentsDep,
    verify_file: bool = True,
) -> schemas.SpanResolution:
    """Check that a span still points at its text in its paper version (rules R1-R4)."""
    resolution = documents.resolve_span(principal, workspace_id, span_id, verify_file=verify_file)
    return schemas.SpanResolution(
        span=schemas.EvidenceSpan.model_validate(resolution.span),
        resolved=resolution.resolved,
        rules=[schemas.LocatorRule.model_validate(rule) for rule in resolution.rules],
        notices=resolution.notices,
    )


# ---------------------------------------------------------------------- extraction
@router.get("/paper-versions/{version_id}/extraction-runs", operation_id="listExtractionRuns")
def list_extraction_runs(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, extraction: ExtractionDep
) -> schemas.ExtractionRunList:
    runs = extraction.list_runs(principal, workspace_id, version_id)
    return schemas.ExtractionRunList(
        items=[schemas.ExtractionRun.model_validate(run) for run in runs]
    )


@router.get("/extraction-runs/{run_id}", operation_id="getExtractionRun")
def get_extraction_run(
    workspace_id: UUID, run_id: UUID, principal: PrincipalDep, extraction: ExtractionDep
) -> schemas.ExtractionRun:
    return schemas.ExtractionRun.model_validate(extraction.get_run(principal, workspace_id, run_id))


@router.get("/paper-versions/{version_id}/research-questions", operation_id="listResearchQuestions")
def list_research_questions(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, extraction: ExtractionDep
) -> schemas.ResearchQuestionList:
    records = extraction.research_questions(principal, workspace_id, version_id)
    return schemas.ResearchQuestionList(
        items=[
            schemas.ResearchQuestion(
                id=r.question.id,
                paper_version_id=r.question.paper_version_id,
                question_text=r.question.question_text,
                question_kind=r.question.question_kind,
                extraction_run_id=r.question.extraction_run_id,
                origin=r.question.origin,
                review_status=r.question.review_status,
                evidence=_links(r.evidence),
            )
            for r in records
        ]
    )


@router.get("/paper-versions/{version_id}/results", operation_id="listResults")
def list_results(
    workspace_id: UUID, version_id: UUID, principal: PrincipalDep, extraction: ExtractionDep
) -> schemas.ResultList:
    """Reported results with their experiment, its conditions and their evidence."""
    records = extraction.results(principal, workspace_id, version_id)
    return schemas.ResultList(items=[_result(record) for record in records])


@router.get("/entities", operation_id="listEntities")
def list_entities(
    workspace_id: UUID,
    principal: PrincipalDep,
    extraction: ExtractionDep,
    entity_type: EntityType | None = None,
    q: Annotated[str | None, Query(max_length=200)] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.EntityList:
    records = extraction.list_entities(
        principal, workspace_id, entity_type=entity_type, query=q, limit=limit, offset=offset
    )
    return schemas.EntityList(
        items=[
            schemas.Entity(
                id=r.entity.id,
                entity_type=r.entity.entity_type,
                canonical_name=r.entity.canonical_name,
                description=r.entity.description,
                mention_count=r.mention_count,
            )
            for r in records
        ]
    )


def _links(links: list[EvidenceLink]) -> list[schemas.EvidenceLink]:
    return [schemas.EvidenceLink.model_validate(link) for link in links]


def _entity(entity: Entity | None) -> schemas.EntityRef | None:
    return schemas.EntityRef.model_validate(entity) if entity else None


def _result(record: ResultRecord) -> schemas.Result:
    result = record.result
    return schemas.Result(
        id=result.id,
        paper_version_id=result.paper_version_id,
        experiment=schemas.Experiment(
            id=record.experiment.id,
            label=record.experiment.label,
            review_status=record.experiment.review_status,
            conditions=[schemas.Condition.model_validate(c) for c in record.conditions],
        ),
        subject=_entity(record.subject),
        metric=_entity(record.metric),
        value_text=result.value_text,
        value_numeric=float(result.value_numeric) if result.value_numeric is not None else None,
        unit=result.unit,
        direction=result.direction,
        value_origin=result.value_origin,
        value_matches_evidence=result.value_matches_evidence,
        extraction_run_id=result.extraction_run_id,
        origin=result.origin,
        review_status=result.review_status,
        evidence=_links(record.evidence),
    )


def _comparability(found: Comparability | None) -> schemas.Comparability | None:
    return schemas.Comparability.model_validate(found.as_json()) if found else None


def _project_result(row: ProjectResult) -> schemas.ProjectResult:
    return schemas.ProjectResult(
        **_result(row.record).model_dump(),
        paper_id=row.paper.id,
        paper_title=row.paper.title,
        version_label=row.version.version_label,
        comparability=_comparability(row.comparability),
    )


@router.get(
    "/projects/{project_id}/results",
    operation_id="listProjectResults",
    tags=["analysis"],
)
def list_project_results(
    workspace_id: UUID,
    project_id: UUID,
    principal: PrincipalDep,
    extraction: ExtractionDep,
    metric_id: UUID | None = None,
    reference_result_id: UUID | None = None,
) -> schemas.ProjectResultTable:
    """Results reported for one metric by the latest version of each paper in the project.

    Rows are ordered best value first. With ``reference_result_id`` every other row says
    whether it is comparable with that result, and which conditions decided it: the level is
    computed by code from the recorded conditions, never by a model (Domain Specification §6).
    Without ``metric_id`` the metric used by the most results is shown.
    """
    table = extraction.project_results(
        principal,
        workspace_id,
        project_id,
        metric_id=metric_id,
        reference_result_id=reference_result_id,
    )
    return schemas.ProjectResultTable(
        metrics=[
            schemas.MetricUsage(metric=schemas.EntityRef.model_validate(entity), result_count=n)
            for entity, n in table.metrics
        ],
        metric=schemas.EntityRef.model_validate(table.metric) if table.metric else None,
        reference_result_id=table.reference.record.result.id if table.reference else None,
        items=[_project_result(row) for row in table.rows],
    )
