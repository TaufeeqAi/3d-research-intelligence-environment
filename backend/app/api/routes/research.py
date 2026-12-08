from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api import schemas
from app.api.dependencies import IndexingDep, PrincipalDep, ResearchDep, RetrievalDep
from app.api.errors import ERROR_RESPONSES, SEARCH_ERROR_RESPONSES
from app.application.retrieval.service import SearchOutcome
from app.domain.retrieval.records import RunRecord

router = APIRouter(prefix="/workspaces/{workspace_id}", tags=["research"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0)]


def _search_out(outcome: SearchOutcome) -> schemas.SearchResponse:
    retrieved = outcome.retrieved
    return schemas.SearchResponse(
        retrieval_run_id=outcome.run.id,
        mode=retrieved.mode,
        plan=schemas.QueryPlan.model_validate(retrieved.plan.as_json()),
        coverage=schemas.Coverage.model_validate(outcome.corpus.as_json()),
        candidates_considered=retrieved.candidates_considered,
        duplicates_removed=retrieved.duplicates_removed,
        reranker=retrieved.reranker,
        graph=schemas.GraphLeads.model_validate(retrieved.notes["graph"])
        if "graph" in retrieved.notes
        else None,
        hits=[
            schemas.SearchHit(
                rank=hit.rank,
                retrieval_score=hit.retrieval_score,
                rerank_score=hit.rerank_score,
                chunk_id=hit.chunk.id,
                chunk_type=hit.chunk.chunk_type,
                paper_id=hit.paper_id,
                paper_title=hit.paper_title,
                paper_version_id=hit.chunk.paper_version_id,
                version_label=hit.version_label,
                parse_run_id=hit.chunk.parse_run_id,
                section=hit.chunk.heading_text,
                section_kind=hit.chunk.section_kind,
                page_start=hit.chunk.page_start,
                page_end=hit.chunk.page_end,
                char_start=hit.chunk.char_start,
                char_end=hit.chunk.char_end,
                table_id=hit.chunk.table_id,
                text=hit.chunk.text,
            )
            for hit in retrieved.hits
        ],
    )


def _run_out(run: RunRecord) -> schemas.ResearchRun:
    return schemas.ResearchRun(
        id=run.id,
        project_id=run.project_id,
        status=run.status,
        question=str(run.inputs.get("question", "")),
        created_at=run.created_at,
        finished_at=run.finished_at,
        answer=schemas.Answer.model_validate(run.outputs) if run.outputs else None,
        error=schemas.RunFailure.model_validate(run.error) if run.error else None,
        versions=dict(run.versions),
    )


@router.post(
    "/projects/{project_id}/search",
    operation_id="searchProject",
    status_code=status.HTTP_200_OK,
    responses=SEARCH_ERROR_RESPONSES,
)
def search_project(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.SearchRequest,
    principal: PrincipalDep,
    retrieval: RetrievalDep,
) -> schemas.SearchResponse:
    """Passages of the project's papers that best match a query.

    Only the papers selected into the project are searched, in the caller's tenant and
    workspace. Every hit carries the paper version and the location it comes from.
    """
    outcome = retrieval.search(
        principal,
        workspace_id,
        project_id,
        query=body.query,
        mode=body.mode,
        top_k=body.top_k,
        paper_ids=body.paper_ids,
        use_graph=body.use_graph,
    )
    return _search_out(outcome)


@router.post(
    "/projects/{project_id}/research-runs",
    operation_id="askResearchQuestion",
    status_code=status.HTTP_201_CREATED,
    responses=SEARCH_ERROR_RESPONSES,
)
def ask_research_question(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.AskRequest,
    principal: PrincipalDep,
    research: ResearchDep,
) -> schemas.ResearchRun:
    """Answer a question from the project's papers.

    The answer consists of statements that each cite evidence spans. A statement is included
    only after its quotations were found in the cited passages, its numbers were compared with
    them, and its support was established; the rest is returned under ``unsupported`` with the
    reason. When the papers do not contain the answer the status says so, with what was
    searched. A run whose model provider failed is returned with status ``failed``.
    """
    run = research.ask(
        principal,
        workspace_id,
        project_id,
        question=body.question,
        mode=body.mode,
        top_k=body.top_k,
        paper_ids=body.paper_ids,
    )
    return _run_out(run)


@router.get(
    "/projects/{project_id}/research-runs",
    operation_id="listResearchRuns",
    responses=ERROR_RESPONSES,
)
def list_research_runs(
    workspace_id: UUID,
    project_id: UUID,
    principal: PrincipalDep,
    research: ResearchDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.ResearchRunList:
    runs = research.list_runs(principal, workspace_id, project_id, limit, offset)
    return schemas.ResearchRunList(items=[_run_out(run) for run in runs])


@router.get(
    "/projects/{project_id}/research-runs/{run_id}",
    operation_id="getResearchRun",
    responses=ERROR_RESPONSES,
)
def get_research_run(
    workspace_id: UUID,
    project_id: UUID,
    run_id: UUID,
    principal: PrincipalDep,
    research: ResearchDep,
) -> schemas.ResearchRun:
    """A stored run with its answer and evidence bundle, as it was given."""
    return _run_out(research.get(principal, workspace_id, project_id, run_id))


@router.get("/search-index", operation_id="getSearchIndexStatus", responses=SEARCH_ERROR_RESPONSES)
def get_search_index_status(
    workspace_id: UUID, principal: PrincipalDep, indexing: IndexingDep
) -> schemas.SearchIndexStatus:
    """Whether the search index holds a point for every chunk of the workspace, and no more."""
    state = indexing.status_for(principal, workspace_id)
    projection = state.projection
    return schemas.SearchIndexStatus(
        collection=state.collection,
        projection_version=projection.version if projection else None,
        projection_status=projection.status if projection else None,
        built_at=projection.built_at if projection else None,
        chunks=state.chunks,
        points=state.points,
        missing_points=state.missing_points,
        orphan_points=state.orphan_points,
        in_sync=state.in_sync,
    )
