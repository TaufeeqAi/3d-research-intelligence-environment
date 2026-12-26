"""Adapters and services chosen from the settings. Shared by the API and the worker."""

import secrets
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING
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
from app.application.lifecycle.deletion import DeletionService, DeletionSettings
from app.application.lifecycle.export import ExportRunner, ExportService, ExportSettings
from app.application.lifecycle.operator import LifecycleOperator
from app.application.lifecycle.retention import RetentionPeriods, RetentionService
from app.application.lifecycle.runner import DeletionRunner, RunnerSettings
from app.application.lifecycle.work import LifecycleWorker
from app.application.limits import (
    AtOnce,
    Limits,
    LimitStore,
    PerCaller,
    Quota,
    RequestClass,
    RequestLimiter,
)
from app.application.ports import (
    AccessTokenVerifier,
    BlobStore,
    ChunkIndex,
    CommunityReporter,
    CounterEvidenceJudge,
    CredentialCipher,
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
from app.application.system.readiness import CallableProbe, DependencyProbe
from app.core.config import Settings
from app.domain.ai.models import ChoiceKind, ModelTask, ProviderId
from app.domain.graphrag.models import IndexConfiguration, ReviewPolicy
from app.domain.research.planning import RuleBasedPlanner
from app.domain.research.routing import parse_paths
from app.domain.retrieval.chunking import ChunkingSettings
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import EmbedderIdentity, RetrievalMode, collection_name
from app.infrastructure.observability.observer import OpenTelemetryObserver
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore

if TYPE_CHECKING:
    from sqlalchemy import Engine

    from app.infrastructure.parsing.sandbox import SandboxedPdfParser
    from app.infrastructure.storage.s3 import S3BlobStore


def _secret(value: object) -> str | None:
    getter = getattr(value, "get_secret_value", None)
    return getter() if getter is not None else None


def object_store(settings: Settings) -> S3BlobStore | FilesystemBlobStore:
    """The store behind every tenant's view of it, for keys of any tenant. Only readiness,
    exports, deletions and operator commands use it directly (ADR-031); services get the
    tenant-scoped stores of ``blob_store_factory``."""
    if settings.storage_backend == "s3":
        from app.infrastructure.storage.s3 import S3BlobStore

        return S3BlobStore(
            bucket=settings.s3_bucket,
            endpoint_url=settings.s3_endpoint_url,
            access_key=_secret(settings.s3_access_key),
            secret_key=_secret(settings.s3_secret_key),
            region=settings.s3_region,
            create_bucket=settings.environment in {"local", "test", "ci"},
        )
    return FilesystemBlobStore(Path(settings.storage_path))


def blob_store_factory(
    settings: Settings, shared: S3BlobStore | FilesystemBlobStore | None = None
) -> Callable[[UUID], BlobStore]:
    """A store per tenant that refuses keys of any other tenant (SEC-TI-2)."""
    shared = shared or object_store(settings)

    @cache
    def for_tenant(tenant_id: UUID) -> BlobStore:
        return TenantScopedStore(shared, tenant_id)

    return for_tenant


# ----------------------------------------------------------------------------------- limits
_MINUTE = 60
_HOUR = 3600


def request_limits(settings: Settings) -> Limits:
    def per(window: int, amounts: tuple[int, int]) -> PerCaller:
        user, tenant = amounts
        return PerCaller(Quota(user, window), Quota(tenant, window))

    return Limits(
        quotas={
            RequestClass.READ: per(_MINUTE, settings.limit_reads),
            RequestClass.WRITE: per(_MINUTE, settings.limit_writes),
            RequestClass.SEARCH: per(_MINUTE, settings.limit_searches),
            RequestClass.UPLOAD: per(_MINUTE, settings.limit_uploads),
            RequestClass.MODEL: per(_MINUTE, settings.limit_model_work),
            RequestClass.EXPORT: per(_HOUR, settings.limit_exports),
        },
        places={
            RequestClass.UPLOAD: AtOnce(*settings.at_once_uploads),
            RequestClass.MODEL: AtOnce(*settings.at_once_model_work),
            RequestClass.EXPORT: AtOnce(*settings.at_once_exports),
        },
        public=Quota(settings.limit_public, _MINUTE),
        failed_sign_ins=Quota(settings.limit_failed_sign_ins, _MINUTE),
    )


@dataclass(frozen=True)
class LimitStack:
    limiter: RequestLimiter
    # Whether the shared store answers. None when the counts live in this process.
    probe: DependencyProbe | None


def limit_stack(settings: Settings) -> LimitStack:
    from app.infrastructure.limits import MemoryLimitStore, StandbyLimitStore

    store: LimitStore = MemoryLimitStore()
    probe: DependencyProbe | None = None
    if settings.rate_limit_store == "redis":
        from app.infrastructure.limits.redis import RedisLimitStore, connect

        shared = RedisLimitStore(connect(_secret(settings.redis_url) or ""))
        store = StandbyLimitStore(shared, store, share=settings.rate_limit_fallback_share)
        probe = CallableProbe("limit_store", shared.reachable)
    # Without a configured secret each process hashes addresses in its own way, which is only
    # right when it also counts alone.
    secret = _secret(settings.rate_limit_secret) or secrets.token_hex(32)
    limiter = RequestLimiter(
        request_limits(settings),
        store,
        process=MemoryLimitStore(),
        address_key=secret.encode(),
    )
    return LimitStack(limiter, probe)


def document_parser(settings: Settings) -> SandboxedPdfParser:
    from app.infrastructure.parsing.sandbox import SandboxedPdfParser

    return SandboxedPdfParser(
        timeout_seconds=settings.parser_timeout_seconds,
        memory_bytes=settings.parser_memory_bytes,
        max_pages=settings.parser_max_pages,
        require_kernel_isolation=settings.parser_isolation_required,
    )


def extraction_adapters(settings: Settings) -> tuple[Extractor, SupportVerifier | None]:
    if settings.extractor == "anthropic":
        from app.infrastructure.extraction.claude import (
            ClaudeExtractor,
            ClaudeSupportVerifier,
        )
        from app.infrastructure.llm.factory import anthropic_client

        client = anthropic_client(_secret(settings.anthropic_api_key))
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
        observer=OpenTelemetryObserver(),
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
        from app.infrastructure.extraction.claude import ClaudeSupportVerifier
        from app.infrastructure.llm.factory import anthropic_client
        from app.infrastructure.synthesis.claude import ClaudeSynthesizer

        client = anthropic_client(_secret(settings.anthropic_api_key))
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
        from app.infrastructure.llm.factory import anthropic_client
        from app.infrastructure.synthesis.counterevidence import ClaudeCounterEvidenceJudge

        client = anthropic_client(_secret(settings.anthropic_api_key))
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
        observer=OpenTelemetryObserver(),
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
                token_budget=settings.counterevidence_token_budget,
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
        observer=OpenTelemetryObserver(),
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
    from app.infrastructure.graphrag.claude import ClaudeCommunityReporter
    from app.infrastructure.llm.factory import anthropic_client

    client = anthropic_client(_secret(settings.anthropic_api_key))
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
        observer=OpenTelemetryObserver(),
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
    private = settings.private_model_endpoints_allowed
    factory = ProviderAdapterFactory(allow_private=private)
    models = RoutedTaskModels(uow, cipher, factory, defaults, builtins)
    gateway = HttpProviderGateway(allow_private=private)
    service = AiSettingsService(uow, cipher, gateway, server_choices(settings))
    return ModelStack(cipher, models, service)


# ------------------------------------------------------------ export, deletion, retention
@dataclass(frozen=True, slots=True)
class LifecycleStack:
    """Exports and deletions (ADR-031): the API's use cases and the worker's share."""

    deletions: DeletionService
    exports: ExportService
    worker: LifecycleWorker


def deletion_settings(settings: Settings) -> DeletionSettings:
    return DeletionSettings(
        grace=timedelta(days=settings.deletion_grace_days),
        settle=timedelta(seconds=settings.deletion_settle_seconds),
    )


def _export_runner(settings: Settings, uow: UnitOfWorkFactory, engine: Engine) -> ExportRunner:
    from app.infrastructure.postgres.exports import PostgresExportSource

    return ExportRunner(
        uow,
        PostgresExportSource(engine),
        object_store(settings),
        settings=ExportSettings(
            keep=timedelta(hours=settings.export_keep_hours),
            max_bytes=settings.export_max_bytes,
            scratch=Path(settings.export_scratch_path) if settings.export_scratch_path else None,
            lease=timedelta(seconds=settings.worker_lease_seconds),
        ),
    )


def lifecycle_stack(
    settings: Settings, uow: UnitOfWorkFactory, engine: Engine, index: ChunkIndex
) -> LifecycleStack:
    from app.infrastructure.postgres.repositories.lifecycle import PostgresLifecycleQueue
    from app.infrastructure.storage.ledger import StoredDeletionLedger

    objects = object_store(settings)
    runner = DeletionRunner(
        uow,
        objects,
        index,
        StoredDeletionLedger(objects),
        settings=RunnerSettings(lease=timedelta(seconds=settings.worker_lease_seconds)),
    )
    return LifecycleStack(
        DeletionService(uow, settings=deletion_settings(settings)),
        ExportService(uow, objects),
        LifecycleWorker(
            PostgresLifecycleQueue(engine),
            runner,
            _export_runner(settings, uow, engine),
            lease_seconds=settings.worker_lease_seconds,
        ),
    )


@dataclass(frozen=True, slots=True)
class OperatorStack:
    """What the operator commands for deletion and retention use (ADR-031)."""

    operator: LifecycleOperator
    retention: RetentionService


def operator_stack(
    settings: Settings, uow: UnitOfWorkFactory, owner_engine: Engine, index: ChunkIndex
) -> OperatorStack:
    """``owner_engine`` and ``uow`` connect as the schema owner: these commands work across
    tenants and record what the application role may not."""
    from app.infrastructure.postgres.maintenance import PostgresLifecycleMaintenance
    from app.infrastructure.storage.ledger import StoredDeletionLedger

    objects = object_store(settings)
    ledger = StoredDeletionLedger(objects)
    maintenance = PostgresLifecycleMaintenance(owner_engine)
    # A command works on one deletion until it is done.
    runner = DeletionRunner(
        uow, objects, index, ledger, settings=RunnerSettings(slice=timedelta(days=1))
    )
    return OperatorStack(
        LifecycleOperator(
            uow, maintenance, runner, objects, index, ledger, settings=deletion_settings(settings)
        ),
        RetentionService(
            maintenance,
            _export_runner(settings, uow, owner_engine),
            periods=RetentionPeriods(
                operational=timedelta(days=settings.retention_operational_days),
                audit=timedelta(days=settings.retention_audit_days),
            ),
        ),
    )
