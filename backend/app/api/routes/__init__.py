"""Versioned API routers."""

from fastapi import APIRouter, Depends

from app.api.dependencies import get_person
from app.api.routes import (
    access,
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
    lifecycle,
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
# Closed to API tokens as a whole, whatever their scopes (ADR-035): provider keys, export and
# deletion, and the access to the organization itself.
_people_only = [Depends(get_person)]
api_router.include_router(ai.router, dependencies=_people_only)
api_router.include_router(lifecycle.router, dependencies=_people_only)
api_router.include_router(access.router, dependencies=_people_only)
