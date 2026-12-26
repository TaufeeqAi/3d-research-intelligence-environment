"""Composition root: builds the FastAPI application and wires adapters to services.

Run locally with:  uv run uvicorn app.main:create_app --factory --reload
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app import __version__
from app.api.client_address import networks
from app.api.dependencies import DEV_SUBJECT_HEADER
from app.api.errors import install_error_handlers
from app.api.guard import RequestBounds, RequestGuard
from app.api.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from app.api.protection import RequestHeadMiddleware, ResponseHeadersMiddleware
from app.api.routes import api_router
from app.api.unexpected import UnexpectedErrorMiddleware
from app.application.claims.service import ClaimService
from app.application.extraction.service import ExtractionReadService
from app.application.graph.scene import SceneService
from app.application.identity.api_tokens import ApiTokenAuthenticator, ApiTokenService
from app.application.identity.service import IdentityService
from app.application.identity.sessions import SessionService
from app.application.ingestion.service import IngestionService
from app.application.library.documents import DocumentService
from app.application.library.service import LibraryService
from app.application.system.readiness import CallableProbe, DependencyProbe, ReadinessService
from app.composition import (
    access_token_verifier,
    analysis_stack,
    blob_store_factory,
    graph_stack,
    graphrag_stack,
    lifecycle_stack,
    limit_stack,
    model_stack,
    object_store,
    retrieval_stack,
)
from app.core.config import Settings, get_settings
from app.core.logging import configure_logging, get_logger
from app.core.telemetry import (
    configure_metrics,
    configure_tracing,
    flush_telemetry,
    instrument_app,
)
from app.infrastructure.postgres.database import Database, PostgresProbe
from app.infrastructure.postgres.unit_of_work import (
    PostgresApiTokenDirectory,
    PostgresPrincipalDirectory,
    PostgresUnitOfWorkFactory,
)
from app.monitoring import watch_api


def request_bounds(settings: Settings) -> RequestBounds:
    return RequestBounds(
        json_bytes=settings.request_max_bytes,
        upload_bytes=settings.upload_max_bytes,
        pause_seconds=settings.request_pause_seconds,
        upload_seconds=settings.request_upload_seconds,
        answer_seconds=settings.request_answer_seconds,
        model_answer_seconds=settings.request_model_answer_seconds,
    )


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)
    tracer_provider = configure_tracing(settings)
    logger = get_logger(__name__)

    database = Database(settings.database_url, pool_size=settings.database_pool_size)
    units_of_work = PostgresUnitOfWorkFactory(database.engine)
    limits = limit_stack(settings)
    guard = RequestGuard(
        limits.limiter,
        request_bounds(settings),
        trusted_proxies=networks(settings.trusted_proxies),
        asks_a_server=limits.probe is not None,
    )

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        logger.info(
            "app.started",
            environment=settings.environment,
            version=__version__,
            auth_mode=settings.auth_mode,
        )
        yield
        logger.info("app.stopped")
        flush_telemetry()
        guard.close()
        database.dispose()

    app = FastAPI(
        title="Research Intelligence API",
        version=__version__,
        lifespan=lifespan,
        openapi_url="/api/v1/openapi.json" if settings.api_docs_enabled else None,
        docs_url="/api/docs" if settings.api_docs_enabled else None,
        redoc_url=None,
    )
    app.state.settings = settings
    app.state.database = database
    app.state.request_guard = guard
    app.state.identity = IdentityService(
        PostgresPrincipalDirectory(database.engine),
        units_of_work,
        tokens=access_token_verifier(settings),
    )
    app.state.api_token_authenticator = ApiTokenAuthenticator(
        PostgresApiTokenDirectory(database.engine), units_of_work
    )
    app.state.api_tokens = ApiTokenService(
        units_of_work, max_lifetime_days=settings.api_token_max_days
    )
    app.state.sessions = SessionService(units_of_work)
    app.state.library = LibraryService(units_of_work)
    app.state.claims = ClaimService(units_of_work)
    object_storage = object_store(settings)
    stores = blob_store_factory(settings, object_storage)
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
    lifecycle = lifecycle_stack(settings, units_of_work, database.engine, stack.index)
    app.state.deletions = lifecycle.deletions
    app.state.exports = lifecycle.exports
    app.state.lifecycle_worker = lifecycle.worker
    probes: list[DependencyProbe] = [
        PostgresProbe(database),
        CallableProbe("search_index", stack.index.reachable),
        CallableProbe("object_storage", object_storage.reachable),
    ]
    # Papers that are indexed are searched and questions about them answered without the files.
    app.state.readiness = ReadinessService(probes, optional=("object_storage",), keep_seconds=1)

    # The last one added sees a request first. Refusals and crashes are answered inside of the
    # ones that add headers, so that they carry them too.
    app.add_middleware(UnexpectedErrorMiddleware)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
        allow_headers=["authorization", "content-type", REQUEST_ID_HEADER, DEV_SUBJECT_HEADER],
        # A download's name, and how long to wait; a web page cannot read others.
        expose_headers=[
            REQUEST_ID_HEADER,
            "content-disposition",
            "retry-after",
            "ratelimit",
            "ratelimit-policy",
        ],
    )
    app.add_middleware(
        RequestHeadMiddleware,
        origins=settings.cors_origins,
        hosts=settings.server_names,
        max_header_bytes=settings.request_max_header_bytes,
    )
    app.add_middleware(
        ResponseHeadersMiddleware, hsts_seconds=settings.hsts_seconds if settings.deployed else 0
    )
    app.add_middleware(RequestContextMiddleware)
    app.include_router(api_router)
    install_error_handlers(app)

    instrument_app(app, database.engine, tracer_provider)
    if limits.probe is not None:  # not part of readiness: the API goes on without it
        probes.append(limits.probe)
    watch_api(settings, app, database.engine, probes)
    configure_metrics(settings)
    return app
