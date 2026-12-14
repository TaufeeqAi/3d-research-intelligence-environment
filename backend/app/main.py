"""Composition root: builds the FastAPI application and wires adapters to services.

Run locally with:  uv run uvicorn app.main:create_app --factory --reload
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.dependencies import DEV_SUBJECT_HEADER
from app.api.errors import install_error_handlers
from app.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.api.routes import api_router
from app.application.claims.service import ClaimService
from app.application.extraction.service import ExtractionReadService
from app.application.graph.scene import SceneService
from app.application.identity.service import IdentityService
from app.application.ingestion.service import IngestionService
from app.application.library.documents import DocumentService
from app.application.library.service import LibraryService
from app.application.system.readiness import CallableProbe, ReadinessService
from app.composition import (
    analysis_stack,
    blob_store_factory,
    graph_stack,
    graphrag_stack,
    model_stack,
    retrieval_stack,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.telemetry import configure_tracing, instrument_app, shutdown_tracing
from app.infrastructure.postgres.database import Database, PostgresProbe
from app.infrastructure.postgres.unit_of_work import (
    PostgresPrincipalDirectory,
    PostgresUnitOfWorkFactory,
)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    tracer_provider = configure_tracing(settings)
    logger = get_logger(__name__)

    if settings.auth_mode != "dev":
        raise NotImplementedError(
            "OIDC sign-in is not implemented yet; only RESEARCH_AUTH_MODE=dev can start, and "
            "that mode is refused in staging and production"
        )

    database = Database(settings.database_url, pool_size=settings.database_pool_size)
    units_of_work = PostgresUnitOfWorkFactory(database.engine)

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info("app.started", environment=settings.environment, version=__version__)
        yield
        database.dispose()
        shutdown_tracing()
        logger.info("app.stopped")

    app = FastAPI(
        title="Research Intelligence API",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json",
        docs_url="/api/docs",
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.identity = IdentityService(PostgresPrincipalDirectory(database.engine), units_of_work)
    app.state.library = LibraryService(units_of_work)
    app.state.claims = ClaimService(units_of_work)
    stores = blob_store_factory(settings)
    app.state.ingestion = IngestionService(
        units_of_work, stores, max_upload_bytes=settings.upload_max_bytes
    )
    app.state.documents = DocumentService(units_of_work, stores)
    app.state.extraction = ExtractionReadService(units_of_work)
    ai = model_stack(settings, units_of_work)
    app.state.ai_settings = ai.settings
    stack = retrieval_stack(settings, units_of_work, stores, models=ai.models)
    app.state.search_index = stack.index
    app.state.indexing = stack.indexing
    app.state.retrieval = stack.retrieval
    app.state.research = stack.research
    analysis = analysis_stack(units_of_work, stack)
    app.state.conflicts = analysis.conflicts
    app.state.gaps = analysis.gaps
    app.state.hypotheses = analysis.hypotheses
    graph = graph_stack(units_of_work, stores)
    app.state.graph = graph.service
    app.state.scenes = SceneService(units_of_work, stack.index, stack.indexing.embedder)
    app.state.graph_projector = graph.projector
    communities = graphrag_stack(settings, units_of_work, models=ai.models)
    app.state.graphrag = communities.service
    app.state.graphrag_indexer = communities.indexer
    app.state.readiness = ReadinessService(
        [PostgresProbe(database), CallableProbe("search_index", stack.index.reachable)]
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["authorization", "content-type", REQUEST_ID_HEADER, DEV_SUBJECT_HEADER],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router)
    install_error_handlers(app)

    instrument_app(app, database.engine, tracer_provider)
    return app
