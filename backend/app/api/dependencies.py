"""FastAPI dependencies. Services are created in app.main (the composition root)."""

from typing import Annotated, cast

import structlog
from fastapi import Depends, Request
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer

from app.application.ai.service import AiSettingsService
from app.application.analysis.conflicts import ConflictService
from app.application.analysis.gaps import GapService
from app.application.analysis.hypotheses import HypothesisService
from app.application.claims.service import ClaimService
from app.application.extraction.service import ExtractionReadService
from app.application.graph.scene import SceneService
from app.application.graph.service import GraphService
from app.application.graphrag.service import GraphRagService
from app.application.identity.service import IdentityService
from app.application.ingestion.service import IngestionService
from app.application.library.documents import DocumentService
from app.application.library.service import LibraryService
from app.application.research.service import ResearchService
from app.application.retrieval.indexing import IndexingService
from app.application.retrieval.service import RetrievalService
from app.application.system.readiness import ReadinessService
from app.core.config import Settings
from app.domain.common.errors import UnauthenticatedError
from app.domain.identity.models import Principal

DEV_SUBJECT_HEADER = "X-Dev-Subject"
DEV_ISSUER = "dev"

# Development sign-in (RESEARCH_AUTH_MODE=dev): the header names a registered user. It is for
# local work and automated tests, and the settings refuse it in staging and production.
_dev_subject = APIKeyHeader(
    name=DEV_SUBJECT_HEADER,
    scheme_name="DevelopmentIdentity",
    description="Development only. The external subject of a registered user.",
    auto_error=False,
)
# OIDC sign-in (RESEARCH_AUTH_MODE=oidc, ADR-029): an access token from the configured
# provider. Each mode ignores the other's credential.
_bearer = HTTPBearer(
    scheme_name="OidcAccessToken",
    description="An access token issued by the server's OpenID provider (GET /api/v1/meta).",
    auto_error=False,
)


def get_app_settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def get_readiness_service(request: Request) -> ReadinessService:
    return cast(ReadinessService, request.app.state.readiness)


def get_identity_service(request: Request) -> IdentityService:
    return cast(IdentityService, request.app.state.identity)


def get_library_service(request: Request) -> LibraryService:
    return cast(LibraryService, request.app.state.library)


def get_claim_service(request: Request) -> ClaimService:
    return cast(ClaimService, request.app.state.claims)


def get_ingestion_service(request: Request) -> IngestionService:
    return cast(IngestionService, request.app.state.ingestion)


def get_document_service(request: Request) -> DocumentService:
    return cast(DocumentService, request.app.state.documents)


def get_extraction_service(request: Request) -> ExtractionReadService:
    return cast(ExtractionReadService, request.app.state.extraction)


def get_indexing_service(request: Request) -> IndexingService:
    return cast(IndexingService, request.app.state.indexing)


def get_retrieval_service(request: Request) -> RetrievalService:
    return cast(RetrievalService, request.app.state.retrieval)


def get_research_service(request: Request) -> ResearchService:
    return cast(ResearchService, request.app.state.research)


def get_graph_service(request: Request) -> GraphService:
    return cast(GraphService, request.app.state.graph)


def get_scene_service(request: Request) -> SceneService:
    return cast(SceneService, request.app.state.scenes)


def get_graphrag_service(request: Request) -> GraphRagService:
    return cast(GraphRagService, request.app.state.graphrag)


def get_conflict_service(request: Request) -> ConflictService:
    return cast(ConflictService, request.app.state.conflicts)


def get_gap_service(request: Request) -> GapService:
    return cast(GapService, request.app.state.gaps)


def get_hypothesis_service(request: Request) -> HypothesisService:
    return cast(HypothesisService, request.app.state.hypotheses)


def get_ai_settings_service(request: Request) -> AiSettingsService:
    return cast(AiSettingsService, request.app.state.ai_settings)


IdentityDep = Annotated[IdentityService, Depends(get_identity_service)]


def get_principal(
    identity: IdentityDep,
    settings: Annotated[Settings, Depends(get_app_settings)],
    subject: Annotated[str | None, Depends(_dev_subject)],
    bearer: Annotated[HTTPAuthorizationCredentials | None, Depends(_bearer)],
) -> Principal:
    """The authenticated caller. Tenant and user always come from here, never from the request."""
    if settings.auth_mode == "oidc":
        if bearer is None:
            raise UnauthenticatedError("credentials are required")
        principal = identity.authenticate_token(bearer.credentials)
    else:
        if not subject:
            raise UnauthenticatedError("credentials are required")
        principal = identity.authenticate(DEV_ISSUER, subject)
    structlog.contextvars.bind_contextvars(
        tenant_id=str(principal.tenant_id), user_id=str(principal.user_id)
    )
    return principal


SettingsDep = Annotated[Settings, Depends(get_app_settings)]
ReadinessDep = Annotated[ReadinessService, Depends(get_readiness_service)]
LibraryDep = Annotated[LibraryService, Depends(get_library_service)]
ClaimsDep = Annotated[ClaimService, Depends(get_claim_service)]
IngestionDep = Annotated[IngestionService, Depends(get_ingestion_service)]
DocumentsDep = Annotated[DocumentService, Depends(get_document_service)]
ExtractionDep = Annotated[ExtractionReadService, Depends(get_extraction_service)]
IndexingDep = Annotated[IndexingService, Depends(get_indexing_service)]
RetrievalDep = Annotated[RetrievalService, Depends(get_retrieval_service)]
ResearchDep = Annotated[ResearchService, Depends(get_research_service)]
GraphDep = Annotated[GraphService, Depends(get_graph_service)]
SceneDep = Annotated[SceneService, Depends(get_scene_service)]
GraphRagDep = Annotated[GraphRagService, Depends(get_graphrag_service)]
ConflictsDep = Annotated[ConflictService, Depends(get_conflict_service)]
GapsDep = Annotated[GapService, Depends(get_gap_service)]
HypothesesDep = Annotated[HypothesisService, Depends(get_hypothesis_service)]
AiSettingsDep = Annotated[AiSettingsService, Depends(get_ai_settings_service)]
PrincipalDep = Annotated[Principal, Depends(get_principal)]
