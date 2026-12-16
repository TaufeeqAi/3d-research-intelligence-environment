"""Versioned API routers."""

from fastapi import APIRouter

from app.api.routes import (
    ai,
    analysis,
    claims,
    documents,
    graph,
    graphrag,
    health,
    identity,
    ingestion,
    library,
    meta,
    research,
)

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(meta.router)
api_router.include_router(identity.router)
api_router.include_router(library.router)
api_router.include_router(claims.router)
api_router.include_router(ingestion.router)
api_router.include_router(documents.router)
api_router.include_router(research.router)
api_router.include_router(graph.router)
api_router.include_router(graphrag.router)
api_router.include_router(analysis.router)
api_router.include_router(ai.router)
