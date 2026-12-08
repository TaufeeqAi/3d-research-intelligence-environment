"""Versioned API routers."""

from fastapi import APIRouter

from app.api.routes import claims, health, identity, library

api_router = APIRouter(prefix="/api/v1")
api_router.include_router(health.router)
api_router.include_router(identity.router)
api_router.include_router(library.router)
api_router.include_router(claims.router)
