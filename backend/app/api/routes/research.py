import contextvars
import json
import queue
import threading
from collections.abc import Iterator, Mapping
from typing import Annotated, Any
from uuid import UUID

import structlog
from fastapi import APIRouter, Depends, Query, status
from fastapi.responses import StreamingResponse

from app.api import schemas
from app.api.dependencies import IndexingDep, PrincipalDep, ResearchDep, RetrievalDep
from app.api.errors import ERROR_RESPONSES, SEARCH_ERROR_RESPONSES, problem_of
from app.api.guard import GuardedRoute, RunningWork, running_work
from app.api.json_limits import MAX_OFFSET
from app.application.retrieval.service import SearchOutcome
from app.domain.common.errors import DomainError
from app.domain.retrieval.records import RunRecord

logger = structlog.get_logger(__name__)

# A comment line sent while a stage runs long, so that proxies keep the stream open.
HEARTBEAT_SECONDS = 15.0

RunningWorkDep = Annotated[RunningWork, Depends(running_work)]

router = APIRouter(route_class=GuardedRoute, prefix="/workspaces/{workspace_id}", tags=["research"])

Limit = Annotated[int, Query(ge=1, le=200)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]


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
        routing=schemas.Routing.model_validate(retrieved.routing.as_json())
        if retrieved.routing
        else None,
        graph=schemas.GraphLeads.model_validate(retrieved.notes["graph"])
        if "graph" in retrieved.notes
        else None,
        structured=schemas.StructuredResults.model_validate(retrieved.structured.as_json())
        if retrieved.structured
        else None,
        graphrag_local=_community_leads(retrieved.notes.get("graphrag_local")),
        graphrag_global=_community_leads(retrieved.notes.get("graphrag_global")),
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


def _community_leads(found: Mapping[str, Any] | None) -> schemas.CommunityLeads | None:
    return schemas.CommunityLeads.model_validate(found) if found else None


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
        paths=body.paths,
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
    reason. Each supported statement is searched against in the same papers, and what was
    found, or that nothing was, is returned under ``counterevidence``. When the papers do not
    contain the answer the status says so, with what was searched. A run whose model provider
    failed is returned with status ``failed``.
    """
    run = research.ask(
        principal,
        workspace_id,
        project_id,
        question=body.question,
        mode=body.mode,
        top_k=body.top_k,
        paper_ids=body.paper_ids,
        paths=body.paths,
    )
    return _run_out(run)


def _event(name: str, data: Mapping[str, Any]) -> str:
    return f"event: {name}\ndata: {json.dumps(data, separators=(',', ':'))}\n\n"


@router.post(
    "/projects/{project_id}/research-runs/stream",
    operation_id="askResearchQuestionStreamed",
    response_class=StreamingResponse,
    responses={
        **SEARCH_ERROR_RESPONSES,
        200: {
            "content": {"text/event-stream": {}},
            "description": "Server-sent events: started, retrieved, drafted, checked, "
            "counterevidence (when a counter-evidence judge is configured), then completed "
            "(the run, as returned by askResearchQuestion) or error (a problem).",
        },
    },
)
def ask_research_question_streamed(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.AskRequest,
    principal: PrincipalDep,
    research: ResearchDep,
    place: RunningWorkDep,
) -> StreamingResponse:
    """Answer a question as askResearchQuestion does, reporting each stage as it finishes.

    Access to the project is checked before the stream starts, so a refused request gets an
    ordinary error response. Once started, the run is kept in the project's history even if
    the client goes away before it ends.
    """
    research.check_project(principal, workspace_id, project_id)
    events: queue.Queue[str | None] = queue.Queue()

    def work() -> None:
        try:
            run = research.ask(
                principal,
                workspace_id,
                project_id,
                question=body.question,
                mode=body.mode,
                top_k=body.top_k,
                paper_ids=body.paper_ids,
                paths=body.paths,
                progress=lambda stage, data: events.put(_event(stage, data)),
            )
            events.put(_event("completed", _run_out(run).model_dump(mode="json")))
        except DomainError as error:
            events.put(_event("error", problem_of(error).model_dump()))
        except Exception:
            logger.exception("research_stream_failed", project_id=str(project_id))
            problem = schemas.Problem(
                title="Internal error",
                status=500,
                detail="the run stopped unexpectedly",
                code="internal_error",
            )
            events.put(_event("error", problem.model_dump()))
        finally:
            events.put(None)
            release()

    # The run outlives the request if the client disconnects; it carries the request's
    # logging context with it, and the place it was given. If the place ended with the request,
    # somebody who hangs up at once could start any number of runs.
    context = contextvars.copy_context()
    thread = threading.Thread(target=context.run, args=(work,), daemon=True)
    release = place.take_over()
    try:
        thread.start()
    except BaseException:
        release()
        raise

    def stream() -> Iterator[str]:
        while True:
            try:
                item = events.get(timeout=HEARTBEAT_SECONDS)
            except queue.Empty:
                yield ": still working\n\n"
                continue
            if item is None:
                return
            yield item

    return StreamingResponse(
        stream(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"},
    )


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
