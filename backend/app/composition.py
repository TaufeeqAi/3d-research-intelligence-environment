"""Adapters and services chosen from the settings. Shared by the API and the worker."""

from collections.abc import Callable
from dataclasses import dataclass
from functools import cache
from pathlib import Path
from uuid import UUID

from app.application.ai.routing import (
    BuiltinAdapters,
    DefaultAdapters,
    RoutedTaskModels,
    ServerChoice,
)
from app.application.ai.service import AiSettingsService
from app.application.analysis.conflicts import ConflictService
from app.application.analysis.gaps import GapService
from app.application.analysis.hypotheses import HypothesisService
from app.application.graph.projection import GraphProjector
from app.application.graph.relations import RelationshipService
from app.application.graph.service import GraphService
from app.application.graphrag.indexer import GraphRagIndexer, GraphRagSettings
from app.application.graphrag.service import GraphRagService
from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.application.ports import (
    AccessTokenVerifier,
    BlobStore,
    ChunkIndex,
    CommunityReporter,
    CounterEvidenceJudge,
    CredentialCipher,
    DocumentParser,
    Embedder,
    Extractor,
    Reranker,
    SupportVerifier,
    Synthesizer,
    TaskModels,
    UnitOfWorkFactory,
)
from app.application.research.counterevidence import CounterEvidenceSearch, CounterSettings
from app.application.research.service import ResearchService, ResearchSettings
from app.application.retrieval.indexing import IndexingService
from app.application.retrieval.service import RetrievalService, RetrievalSettings
from app.core.config import Settings
from app.domain.ai.models import ChoiceKind, ModelTask, ProviderId
from app.domain.graphrag.models import IndexConfiguration, ReviewPolicy
from app.domain.research.planning import RuleBasedPlanner
from app.domain.research.routing import parse_paths
from app.domain.retrieval.chunking import ChunkingSettings
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import EmbedderIdentity, RetrievalMode, collection_name
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore


def _secret(value: object) -> str | None:
    getter = getattr(value, "get_secret_value", None)
    return getter() if getter is not None else None


def blob_store_factory(settings: Settings) -> Callable[[UUID], BlobStore]:
    """A store per tenant that refuses keys of any other tenant (SEC-TI-2)."""
    if settings.storage_backend == "s3":
        from app.infrastructure.storage.s3 import S3BlobStore

        shared: BlobStore = S3BlobStore(
            bucket=settings.s3_bucket,
            endpoint_url=settings.s3_endpoint_url,
            access_key=_secret(settings.s3_access_key),
            secret_key=_secret(settings.s3_secret_key),
            region=settings.s3_region,
            create_bucket=settings.environment in {"local", "test", "ci"},
        )
    else:
        shared = FilesystemBlobStore(Path(settings.storage_path))

    @cache
    def for_tenant(tenant_id: UUID) -> BlobStore:
        return TenantScopedStore(shared, tenant_id)

    return for_tenant


def document_parser(settings: Settings) -> DocumentParser:
    from app.infrastructure.parsing.sandbox import SandboxedPdfParser

    return SandboxedPdfParser(
        timeout_seconds=settings.parser_timeout_seconds,
        memory_bytes=settings.parser_memory_bytes,
        max_pages=settings.parser_max_pages,
    )


def extraction_adapters(settings: Settings) -> tuple[Extractor, SupportVerifier | None]:
    if settings.extractor == "anthropic":
        import anthropic

        from app.infrastructure.extraction.claude import (
            ClaudeExtractor,
            ClaudeSupportVerifier,
        )

        client = anthropic.Anthropic(api_key=_secret(settings.anthropic_api_key), max_retries=3)
        return (
            ClaudeExtractor(client, model=settings.extraction_model),
            ClaudeSupportVerifier(client, model=settings.verification_model),
        )
    from app.infrastructure.extraction.builtin import BuiltinExtractor

    # The rule-based extractor has no independent verifier, so nothing it proposes becomes
    # machine-verified; its items wait for a person (Evidence Policy §5).
    return BuiltinExtractor(), None


def ingestion_pipeline(
    settings: Settings, uow: UnitOfWorkFactory, *, models: TaskModels | None = None
) -> IngestionPipeline:
    extractor, verifier = extraction_adapters(settings)
    return IngestionPipeline(
        uow,
        blob_store_factory(settings),
        document_parser(settings),
        extractor,
        verifier,
        PipelineSettings(
            max_attempts=settings.worker_max_attempts,
            lease_seconds=settings.worker_lease_seconds,
            token_budget=settings.extraction_token_budget,
        ),
        models=models,
    )


# --------------------------------------------------------------------------- retrieval
@dataclass(frozen=True, slots=True)
class RetrievalStack:
    """The search index and the services built on it. Shared by the API and the worker."""

    index: ChunkIndex
    indexing: IndexingService
    retrieval: RetrievalService
    research: ResearchService
    # None when counter-evidence is turned off.
    counter: CounterEvidenceSearch | None


def embedder(settings: Settings) -> Embedder:
    if settings.embedder == "http":
        from app.infrastructure.retrieval.embedding import HttpEmbedder

        return HttpEmbedder(
            base_url=settings.embedding_url or "",
            model=settings.embedding_model or "",
            dimensions=settings.embedding_dimensions,
            api_key=_secret(settings.embedding_api_key),
            model_version=settings.embedding_model_version,
            send_dimensions=settings.embedding_send_dimensions,
        )
    from app.infrastructure.retrieval.embedding import HashingEmbedder

    return HashingEmbedder(settings.embedding_dimensions)


def chunk_index(settings: Settings, identity: EmbedderIdentity, sparse_version: str) -> ChunkIndex:
    from qdrant_client import QdrantClient

    from app.infrastructure.retrieval.qdrant import QdrantChunkIndex

    in_memory = settings.vector_backend == "memory"
    client = (
        QdrantClient(":memory:")
        if in_memory
        else QdrantClient(
            url=settings.qdrant_url,
            api_key=_secret(settings.qdrant_api_key),
            timeout=settings.qdrant_timeout_seconds,
            # The first request finds out whether the server answers; starting must not.
            check_compatibility=False,
        )
    )
    return QdrantChunkIndex(
        client,
        collection=collection_name(settings.index_prefix, identity, sparse_version),
        embedding_key=identity.key,
        dimensions=identity.dimensions,
        payload_indexes=not in_memory,
    )


def answer_adapters(settings: Settings) -> tuple[Synthesizer, SupportVerifier | None]:
    if settings.synthesizer == "anthropic":
        import anthropic

        from app.infrastructure.extraction.claude import ClaudeSupportVerifier
        from app.infrastructure.synthesis.claude import ClaudeSynthesizer

        client = anthropic.Anthropic(api_key=_secret(settings.anthropic_api_key), max_retries=3)
        return (
            ClaudeSynthesizer(client, model=settings.synthesis_model),
            ClaudeSupportVerifier(client, model=settings.verification_model),
        )
    from app.infrastructure.synthesis.extractive import ExtractiveSynthesizer

    # A quotation supports itself, so the quoting synthesizer needs no support check.
    return ExtractiveSynthesizer(), None


def counterevidence_judge(settings: Settings) -> CounterEvidenceJudge | None:
    if settings.counterevidence == "none":
        return None
    if settings.counterevidence == "anthropic":
        import anthropic

        from app.infrastructure.synthesis.counterevidence import ClaudeCounterEvidenceJudge

        client = anthropic.Anthropic(api_key=_secret(settings.anthropic_api_key), max_retries=3)
        return ClaudeCounterEvidenceJudge(client, model=settings.counterevidence_model)
    from app.domain.research.counterevidence import CueJudge

    return CueJudge()


def retrieval_stack(
    settings: Settings,
    uow: UnitOfWorkFactory,
    stores: Callable[[UUID], BlobStore],
    *,
    index: ChunkIndex | None = None,
    models: TaskModels | None = None,
) -> RetrievalStack:
    """``index`` lets a second stack in the same process share an in-memory index; ``models``
    chooses the model of each task per workspace (ADR-027)."""
    model = embedder(settings)
    chunking = ChunkingSettings()
    sparse = Bm25Encoder()
    index = index or chunk_index(settings, model.identity, sparse.version)
    indexing = IndexingService(uow, stores, model, index, chunking=chunking, sparse=sparse)
    reranker: Reranker | None = None
    if settings.reranker == "lexical":
        from app.infrastructure.retrieval.rerank import LexicalReranker

        reranker = LexicalReranker()
    retrieval = RetrievalService(
        uow,
        model,
        index,
        RuleBasedPlanner(),
        reranker=reranker,
        sparse=sparse,
        settings=RetrievalSettings(
            default_mode=RetrievalMode(settings.retrieval_mode),
            top_k=settings.retrieval_top_k,
            candidates=settings.retrieval_candidates,
            chunker_version=chunking.version,
            routed_paths=parse_paths(settings.research_routed_paths),
        ),
        versions=indexing.versions(),
    )
    synthesizer, verifier = answer_adapters(settings)
    judge = counterevidence_judge(settings)
    counter = (
        CounterEvidenceSearch(
            uow,
            stores,
            retrieval,
            judge,
            settings=CounterSettings(
                top_k=settings.counterevidence_top_k,
                max_findings=settings.counterevidence_max_findings,
            ),
            models=models,
        )
        if judge is not None
        else None
    )
    research = ResearchService(
        uow,
        stores,
        retrieval,
        synthesizer,
        verifier,
        counter=counter,
        settings=ResearchSettings(
            top_k=settings.research_top_k,
            max_statements=settings.research_max_statements,
            token_budget=settings.research_token_budget,
        ),
        models=models,
    )
    return RetrievalStack(index, indexing, retrieval, research, counter)


# ------------------------------------------------------------------- research intelligence
@dataclass(frozen=True, slots=True)
class AnalysisStack:
    """Conflict assessments, gap analyses and the hypothesis workbench."""

    conflicts: ConflictService
    gaps: GapService
    hypotheses: HypothesisService


def analysis_stack(uow: UnitOfWorkFactory, retrieval: RetrievalStack) -> AnalysisStack:
    return AnalysisStack(
        ConflictService(uow),
        GapService(uow, retrieval.retrieval),
        HypothesisService(uow, retrieval.retrieval, retrieval.counter),
    )


# ----------------------------------------------------------------------- knowledge graph
@dataclass(frozen=True, slots=True)
class GraphStack:
    """Relationship derivation, the graph projection and its queries."""

    relations: RelationshipService
    projector: GraphProjector
    service: GraphService


def graph_stack(uow: UnitOfWorkFactory, stores: Callable[[UUID], BlobStore]) -> GraphStack:
    relations = RelationshipService(uow, stores)
    return GraphStack(relations, GraphProjector(uow, relations), GraphService(uow))


# ---------------------------------------------------------------------------- GraphRAG
@dataclass(frozen=True, slots=True)
class GraphRagStack:
    """The community index: its builder and the API's use cases."""

    indexer: GraphRagIndexer
    service: GraphRagService


def community_reporter(settings: Settings) -> CommunityReporter | None:
    """None means extractive reports, written by code from the graph."""
    if settings.graphrag_reporter != "anthropic":
        return None
    import anthropic

    from app.infrastructure.graphrag.claude import ClaudeCommunityReporter

    client = anthropic.Anthropic(api_key=_secret(settings.anthropic_api_key), max_retries=3)
    return ClaudeCommunityReporter(client, model=settings.graphrag_report_model)


def graphrag_stack(
    settings: Settings, uow: UnitOfWorkFactory, *, models: TaskModels | None = None
) -> GraphRagStack:
    indexer = GraphRagIndexer(
        uow,
        reporter=community_reporter(settings),
        settings=GraphRagSettings(
            configuration=IndexConfiguration(
                review_policy=ReviewPolicy(settings.graphrag_review_policy),
                include_citations=settings.graphrag_include_citations,
                resolution=settings.graphrag_resolution,
                max_levels=settings.graphrag_max_levels,
            ),
            report_token_budget=settings.graphrag_report_token_budget,
            max_model_reports=settings.graphrag_max_model_reports,
            rebuild_on_change=settings.graphrag_rebuild_on_change,
        ),
        models=models,
    )
    return GraphRagStack(indexer, GraphRagService(uow, indexer))


# ---------------------------------------------------------------------- model providers
@dataclass(frozen=True, slots=True)
class ModelStack:
    """Stored provider keys and the model each task uses (ADR-027)."""

    cipher: CredentialCipher
    # The adapters each workspace uses; pass to the stacks above.
    models: TaskModels
    settings: AiSettingsService


def access_token_verifier(settings: Settings) -> AccessTokenVerifier | None:
    """The bearer token check of RESEARCH_AUTH_MODE=oidc (ADR-029); None in development mode.

    The provider is contacted on the first request that carries a token, not at start, so the
    API starts even while the provider is unreachable.
    """
    if settings.auth_mode != "oidc":
        return None
    from app.infrastructure.identity.oidc import OidcAccessTokenVerifier, ProviderKeys

    issuer, audience = settings.oidc_issuer, settings.oidc_audience
    if not issuer or not audience:
        raise ValueError("RESEARCH_AUTH_MODE=oidc needs RESEARCH_OIDC_ISSUER and _AUDIENCE")
    return OidcAccessTokenVerifier(
        ProviderKeys(issuer),
        audience=audience,
        clock_skew_seconds=settings.oidc_clock_skew_seconds,
    )


def credential_cipher(settings: Settings) -> CredentialCipher:
    from app.infrastructure.secrets.cipher import EnvelopeCipher

    try:
        return EnvelopeCipher.from_config(
            _secret(settings.credentials_key), _secret(settings.credentials_previous_keys)
        )
    except ValueError as error:
        raise ValueError(f"RESEARCH_CREDENTIALS_KEY: {error}") from error


def server_choices(settings: Settings) -> dict[ModelTask, ServerChoice]:
    """What the deployment's configuration uses for each task when nobody chose."""
    claude = ProviderId.ANTHROPIC

    def model_or(flag: str, model: str, otherwise: ChoiceKind) -> ServerChoice:
        if flag == "anthropic":
            return ServerChoice(ChoiceKind.MODEL, claude, model)
        return ServerChoice(otherwise)

    checked = "anthropic" in (settings.extractor, settings.synthesizer)
    return {
        ModelTask.EXTRACTION: model_or(
            settings.extractor, settings.extraction_model, ChoiceKind.BUILTIN
        ),
        ModelTask.SUPPORT_CHECK: model_or(
            "anthropic" if checked else "none", settings.verification_model, ChoiceKind.NONE
        ),
        ModelTask.ANSWER_DRAFTING: model_or(
            settings.synthesizer, settings.synthesis_model, ChoiceKind.BUILTIN
        ),
        ModelTask.COUNTER_EVIDENCE: model_or(
            settings.counterevidence,
            settings.counterevidence_model,
            ChoiceKind.NONE if settings.counterevidence == "none" else ChoiceKind.BUILTIN,
        ),
        ModelTask.THEME_REPORTS: model_or(
            settings.graphrag_reporter, settings.graphrag_report_model, ChoiceKind.BUILTIN
        ),
    }


def model_stack(settings: Settings, uow: UnitOfWorkFactory) -> ModelStack:
    from app.domain.research.counterevidence import CueJudge
    from app.infrastructure.extraction.builtin import BuiltinExtractor
    from app.infrastructure.llm.factory import ProviderAdapterFactory
    from app.infrastructure.llm.gateway import HttpProviderGateway
    from app.infrastructure.synthesis.extractive import ExtractiveSynthesizer

    extractor, extraction_verifier = extraction_adapters(settings)
    synthesizer, answer_verifier = answer_adapters(settings)
    defaults = DefaultAdapters(
        extractor=extractor,
        extraction_verifier=extraction_verifier,
        synthesizer=synthesizer,
        answer_verifier=answer_verifier,
        judge=counterevidence_judge(settings),
        reporter=community_reporter(settings),
    )
    builtins = BuiltinAdapters(BuiltinExtractor(), ExtractiveSynthesizer(), CueJudge())
    cipher = credential_cipher(settings)
    models = RoutedTaskModels(uow, cipher, ProviderAdapterFactory(), defaults, builtins)
    gateway = HttpProviderGateway(allow_private=settings.private_model_endpoints_allowed)
    service = AiSettingsService(uow, cipher, gateway, server_choices(settings))
    return ModelStack(cipher, models, service)
