"""Ports: what the application services need from the outside world.

Adapters live in ``app.infrastructure``. Services depend only on these protocols, so they can be
tested without a database and the storage technology can change without touching them.
"""

from collections.abc import Collection, Mapping, Sequence
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from typing import Any, Protocol
from uuid import UUID

from app.application.identity.ports import AccessRepository
from app.application.lifecycle.ports import LifecycleRepository
from app.domain.ai.budget import TokenBudget
from app.domain.ai.models import (
    ModelTask,
    ProviderCredential,
    ProviderId,
    SealedSecret,
    TaskAssignment,
)
from app.domain.analysis.models import (
    ConflictAssessment,
    ConflictEvidence,
    CoverageRecord,
    ExperimentBaseline,
    ExperimentProposal,
    FalsificationCriterion,
    Hypothesis,
    HypothesisEvidence,
)
from app.domain.claims.models import Claim, ClaimEvidence, ClaimReview
from app.domain.documents.models import DocumentFigure, DocumentSection, DocumentTable
from app.domain.documents.parsed import ParsedDocument
from app.domain.extraction.contracts import (
    ExtractionOutcome,
    ExtractorIdentity,
    SupportQuestion,
    SupportVerdict,
    VerifierIdentity,
)
from app.domain.extraction.models import (
    Condition,
    ConditionSet,
    Entity,
    EntityAlias,
    EntityMentionRecord,
    EvidenceLink,
    Experiment,
    ExtractionRun,
    ResearchQuestion,
    Result,
)
from app.domain.graph.models import (
    Citation,
    CitationMention,
    EntityMergeEvent,
    GraphEdge,
    GraphFilter,
    GraphNode,
    HumanReview,
    MentionRef,
    PaperAuthor,
    Relationship,
)
from app.domain.graphrag.models import Community, CommunityMember, GraphRagIndex, NodeKey
from app.domain.graphrag.reports import CommunityInput, ReporterIdentity, ReportOutcome
from app.domain.identity.models import Principal, Project, ProjectPaper, Workspace
from app.domain.identity.overview import WorkspaceOverview
from app.domain.ingestion.models import IngestionJob
from app.domain.library.corpus import SourceRecord
from app.domain.library.identifiers import PaperIdentifier
from app.domain.library.models import DocumentAsset, EvidenceSpan, Paper, PaperVersion, ParseRun
from app.domain.research.counterevidence import CounterOutcome, JudgeIdentity
from app.domain.research.models import (
    CitationRecord,
    Draft,
    Passage,
    SynthesizerIdentity,
)
from app.domain.research.planning import PaperRef, QueryPlan
from app.domain.retrieval.models import (
    DocumentChunk,
    EmbedderIdentity,
    IndexHit,
    IndexPoint,
    IndexQuery,
    IndexScope,
    RetrievalMode,
)
from app.domain.retrieval.records import EvaluationRun, ProjectionVersion, RunRecord
from app.domain.vocabulary import (
    ConflictOrigin,
    ConflictStatus,
    ConflictType,
    EntityStatus,
    EntityType,
    HypothesisStatus,
    IngestionState,
    RefType,
    ResearchWorkflow,
    ReviewableType,
    ReviewStatus,
    SpanKind,
)


class PrincipalDirectory(Protocol):
    def resolve(self, issuer: str, subject: str) -> Principal | None:
        """The active user behind a verified identity, or None."""
        ...


@dataclass(frozen=True, slots=True)
class VerifiedIdentity:
    """Who a checked credential names: the issuer that vouches for it and its subject there.

    Email and name are what the provider claims, for display and logs; they never identify
    the caller. Only issuer and subject are matched against registered identities.
    """

    issuer: str
    subject: str
    # When the person signed in, as far as the credential tells: a session that was ended on this
    # server is recognised by it (ADR-035).
    session_started_at: datetime
    email: str | None = None
    name: str | None = None


class AccessTokenVerifier(Protocol):
    def verify(self, token: str) -> VerifiedIdentity:
        """The identity a bearer access token proves.

        Raises UnauthenticatedError when the token is not acceptable for any reason, and
        UnavailableError when the provider's signing keys cannot be obtained at all.
        """
        ...


class IdentityRepository(Protocol):
    def organization_exists(self, organization_id: UUID) -> bool: ...
    def organization_names(self, organization_ids: Collection[UUID]) -> dict[UUID, str]: ...
    def add_workspace(self, workspace: Workspace) -> None: ...
    def get_workspace(self, workspace_id: UUID) -> Workspace | None: ...
    def list_workspaces(self, organization_ids: Collection[UUID]) -> list[Workspace]: ...
    def add_project(self, project: Project) -> None: ...
    def get_project(self, workspace_id: UUID, project_id: UUID) -> Project | None: ...
    def list_projects(self, workspace_id: UUID) -> list[Project]: ...
    def add_project_paper(self, selection: ProjectPaper) -> bool:
        """Select a paper into a project. Returns False when it was already selected."""
        ...

    def list_project_papers(self, project_id: UUID) -> list[Paper]: ...
    def remove_project_paper(self, project_id: UUID, paper_id: UUID) -> bool:
        """Drop a paper from a project; False when it was not selected."""
        ...


class LibraryRepository(Protocol):
    def add_paper(self, paper: Paper) -> None: ...
    def get_paper(self, workspace_id: UUID, paper_id: UUID) -> Paper | None: ...
    def list_papers(self, workspace_id: UUID, limit: int, offset: int) -> list[Paper]: ...
    def find_papers_by_identifiers(
        self, workspace_id: UUID, identifiers: Sequence[PaperIdentifier]
    ) -> set[UUID]: ...
    def add_identifiers(self, paper: Paper, identifiers: Sequence[PaperIdentifier]) -> None:
        """Attach identifiers; ones the paper already has are left alone."""
        ...

    def identifiers_of(self, paper_ids: Collection[UUID]) -> dict[UUID, list[PaperIdentifier]]: ...
    def add_version(self, version: PaperVersion, primary_asset: DocumentAsset) -> None: ...
    def get_version(self, workspace_id: UUID, version_id: UUID) -> PaperVersion | None: ...
    def find_version_by_hash(
        self, workspace_id: UUID, content_hash: str
    ) -> PaperVersion | None: ...
    def list_versions(self, workspace_id: UUID, paper_id: UUID) -> list[PaperVersion]: ...
    def latest_versions(
        self, workspace_id: UUID, paper_ids: Collection[UUID]
    ) -> dict[UUID, PaperVersion]:
        """The most recently added version of each paper."""
        ...

    def paper_titles(self, workspace_id: UUID, paper_ids: Collection[UUID]) -> dict[UUID, str]: ...
    def describe_versions(
        self, workspace_id: UUID, version_ids: Collection[UUID]
    ) -> list[tuple[PaperVersion, Paper]]:
        """The versions that exist among ``version_ids``, each with its paper."""
        ...

    def get_asset(self, workspace_id: UUID, asset_id: UUID) -> DocumentAsset | None: ...
    def add_parse_run(self, parse_run: ParseRun) -> None: ...
    def get_parse_run(self, workspace_id: UUID, parse_run_id: UUID) -> ParseRun | None: ...
    def list_parse_runs(self, workspace_id: UUID, paper_version_id: UUID) -> list[ParseRun]: ...
    def add_span(self, span: EvidenceSpan) -> None: ...
    def get_span(self, workspace_id: UUID, span_id: UUID) -> EvidenceSpan | None: ...
    def get_spans(
        self, workspace_id: UUID, span_ids: Collection[UUID]
    ) -> dict[UUID, EvidenceSpan]: ...
    def list_spans(
        self, workspace_id: UUID, paper_version_id: UUID, limit: int, offset: int
    ) -> list[EvidenceSpan]: ...
    def find_parse_run(
        self, asset_id: UUID, parser_name: str, parser_version: str, config_hash: str | None
    ) -> ParseRun | None:
        """A successful earlier parse of the same asset with the same parser and settings."""
        ...

    def add_structure(
        self,
        sections: Sequence[DocumentSection],
        tables: Sequence[DocumentTable],
        figures: Sequence[DocumentFigure],
    ) -> None: ...
    def list_sections(self, parse_run_id: UUID) -> list[DocumentSection]: ...
    def list_tables(self, parse_run_id: UUID) -> list[DocumentTable]: ...
    def list_figures(self, parse_run_id: UUID) -> list[DocumentFigure]: ...
    def get_table(self, workspace_id: UUID, table_id: UUID) -> DocumentTable | None: ...
    def add_spans(self, spans: Sequence[EvidenceSpan]) -> None: ...
    def update_paper_title(self, paper: Paper, title: str) -> bool:
        """Replace the title unless the paper changed since it was read."""
        ...

    def fill_paper_year(self, workspace_id: UUID, paper_id: UUID, year: int) -> bool:
        """Set the year of a paper that has none. False when it already has one."""
        ...

    def add_authors(
        self, paper_id: UUID, tenant_id: UUID, workspace_id: UUID, names: Sequence[str]
    ) -> int:
        """Record author names in order, if the paper has none yet. Returns how many."""
        ...


class ClaimRepository(Protocol):
    def add_claim(self, claim: Claim) -> None: ...
    def get_claim(self, workspace_id: UUID, claim_id: UUID) -> Claim | None: ...
    def list_claims(
        self,
        workspace_id: UUID,
        *,
        paper_version_id: UUID | None,
        project_id: UUID | None,
        review_status: ReviewStatus | None,
        limit: int,
        offset: int,
    ) -> list[Claim]: ...
    def update_review_status(self, claim: Claim, status: ReviewStatus) -> Claim | None:
        """Move the claim to ``status`` unless somebody changed it since it was read."""
        ...

    def mark_superseded(self, claim: Claim, successor_id: UUID) -> Claim | None: ...
    def claims_in_scope(
        self,
        workspace_id: UUID,
        project_id: UUID,
        paper_version_ids: Collection[UUID],
        *,
        claim_ids: Collection[UUID] | None = None,
        review_status: ReviewStatus | None = None,
        limit: int | None = None,
        offset: int = 0,
    ) -> list[Claim]:
        """The current claims of a project: those asserted in it and those of the given paper
        versions, neither rejected nor superseded; only ``claim_ids`` when given. Oldest first;
        all of them unless ``limit`` is given."""
        ...

    def evidence_of_claims(self, claim_ids: Collection[UUID]) -> list[ClaimEvidence]: ...
    def add_evidence(self, link: ClaimEvidence) -> None: ...
    def get_evidence(self, claim_id: UUID, link_id: UUID) -> ClaimEvidence | None: ...
    def list_evidence(self, claim_id: UUID) -> list[ClaimEvidence]: ...
    def save_verification(self, link: ClaimEvidence) -> bool:
        """Store a verification outcome unless the link changed since it was read."""
        ...

    def add_review(self, review: ClaimReview) -> None: ...
    def list_reviews(self, claim_id: UUID) -> list[ClaimReview]: ...
    def add_snapshot(
        self, claim: Claim, change_kind: str, snapshot: Mapping[str, Any], created_by: UUID | None
    ) -> int:
        """Append the claim's current state to its history. Returns the version number."""
        ...


class IngestionRepository(Protocol):
    def add_job(self, job: IngestionJob) -> None: ...
    def get_job(self, workspace_id: UUID, job_id: UUID) -> IngestionJob | None: ...
    def get_job_any_workspace(self, job_id: UUID) -> IngestionJob | None:
        """For the worker, which learns the job id before it knows the workspace."""
        ...

    def list_jobs(
        self,
        workspace_id: UUID,
        *,
        state: IngestionState | None,
        paper_version_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[IngestionJob]: ...
    def unfinished_job_for_version(self, paper_version_id: UUID) -> IngestionJob | None: ...
    def save_job(self, job: IngestionJob) -> IngestionJob | None:
        """Store the job's new state unless it changed since it was read. Returns the stored
        job (with its new row version), or None when somebody else changed it first."""
        ...

    def outbox_delivery(self, event_id: UUID) -> OutboxDelivery | None:
        """How far the delivery of an outbox event is; None if there is no such event."""
        ...

    def requeue_event(self, event_id: UUID) -> bool:
        """Queue an event that was given up again. False when it was not given up."""
        ...


class ExtractionRepository(Protocol):
    def add_run(self, run: ExtractionRun) -> None: ...
    def get_run(self, workspace_id: UUID, run_id: UUID) -> ExtractionRun | None: ...
    def find_succeeded_run(self, parse_run_id: UUID, config_hash: str) -> ExtractionRun | None: ...
    def finish_run(self, run: ExtractionRun) -> None:
        """Store the final state of a running run. A finished run is immutable afterwards."""
        ...

    def list_runs(self, workspace_id: UUID, paper_version_id: UUID) -> list[ExtractionRun]: ...
    def register_prompt(
        self, name: str, version: str, template: str, content_hash: str
    ) -> None: ...

    def register_schema(
        self, name: str, version: str, json_schema: Mapping[str, Any], content_hash: str
    ) -> None: ...
    def register_model(
        self, provider: str, model_name: str, model_version: str, purpose: str
    ) -> None: ...
    def add_condition_set(
        self, condition_set: ConditionSet, conditions: Sequence[Condition]
    ) -> None: ...
    def add_research_question(self, question: ResearchQuestion) -> None: ...
    def add_experiment(self, experiment: Experiment) -> None: ...
    def add_result(self, result: Result) -> None: ...
    def add_links(self, table: str, links: Sequence[EvidenceLink]) -> None:
        """Evidence links of research questions, experiments or results."""
        ...

    def set_review_status(self, table: str, item_id: UUID, status: ReviewStatus) -> None: ...
    def list_research_questions(
        self, workspace_id: UUID, paper_version_id: UUID
    ) -> list[ResearchQuestion]: ...
    def list_results(self, workspace_id: UUID, paper_version_id: UUID) -> list[Result]: ...
    def list_experiments(self, workspace_id: UUID, paper_version_id: UUID) -> list[Experiment]: ...
    def get_results(self, workspace_id: UUID, result_ids: Collection[UUID]) -> list[Result]: ...
    def results_of_versions(
        self, workspace_id: UUID, paper_version_ids: Collection[UUID]
    ) -> list[Result]: ...
    def experiments_of_versions(
        self, workspace_id: UUID, paper_version_ids: Collection[UUID]
    ) -> list[Experiment]: ...
    def list_conditions(self, condition_set_ids: Collection[UUID]) -> list[Condition]: ...
    def list_links(self, table: str, owner_ids: Collection[UUID]) -> list[EvidenceLink]: ...
    def find_entities(self, workspace_id: UUID, entity_type: EntityType, key: str) -> list[Entity]:
        """Active entities whose name or an alias has this comparison key."""
        ...

    def add_entity(self, entity: Entity) -> None: ...
    def add_alias(self, alias: EntityAlias) -> None: ...
    def add_mention(self, mention: EntityMentionRecord) -> None: ...
    def get_entities(self, entity_ids: Collection[UUID]) -> dict[UUID, Entity]: ...
    def list_entities(
        self,
        workspace_id: UUID,
        *,
        entity_type: EntityType | None,
        query: str | None,
        limit: int,
        offset: int,
    ) -> list[Entity]: ...
    def mention_counts(self, entity_ids: Collection[UUID]) -> dict[UUID, int]: ...
    def link_claim_entity(self, claim: Claim, entity_id: UUID, role: str) -> None: ...


class RetrievalRepository(Protocol):
    """Chunks, projection versions and the records of retrieval, research and evaluation runs."""

    def add_chunks(self, chunks: Sequence[DocumentChunk]) -> None:
        """Store chunks; ones that already exist are left alone."""
        ...

    def list_chunks(self, parse_run_id: UUID, chunker_version: str) -> list[DocumentChunk]: ...
    def get_chunks(
        self, workspace_id: UUID, chunk_ids: Collection[UUID]
    ) -> dict[UUID, DocumentChunk]: ...
    def chunk_ids_of_version(self, paper_version_id: UUID) -> set[UUID]: ...
    def delete_chunks(self, chunk_ids: Collection[UUID]) -> None: ...
    def indexed_parse_runs(
        self, workspace_id: UUID, paper_ids: Collection[UUID] | None, chunker_version: str
    ) -> list[tuple[UUID, UUID, UUID]]:
        """(paper, paper version, parse run) of everything that has chunks, in a stable order."""
        ...

    def latest_parse_runs(self, workspace_id: UUID) -> list[ParseRun]: ...
    def paper_of_version(self, paper_version_id: UUID) -> UUID | None: ...
    def version_labels(self, version_ids: Collection[UUID]) -> dict[UUID, tuple[UUID, str]]: ...
    def find_span(
        self,
        parse_run_id: UUID,
        span_kind: SpanKind,
        char_start: int | None,
        char_end: int | None,
        table_id: UUID | None,
        content_hash: str,
    ) -> EvidenceSpan | None: ...
    def chunks_for_spans(
        self, span_ids: Collection[UUID], chunker_version: str
    ) -> dict[UUID, UUID]:
        """The chunk that contains each span: the same parse run, an overlapping character
        range for text, the same table for a table cell. Spans in no chunk are absent."""
        ...

    def current_projection(self, workspace_id: UUID, name: str) -> ProjectionVersion | None: ...
    def add_projection(self, projection: ProjectionVersion) -> None:
        """Store a new version; the version that was current becomes stale."""
        ...

    def add_run(self, kind: str, run: RunRecord) -> None: ...
    def finish_run(self, kind: str, run: RunRecord) -> None:
        """Store the final state of a running run. A finished run is immutable afterwards."""
        ...

    def get_run(
        self,
        kind: str,
        project_id: UUID,
        run_id: UUID,
        *,
        workflow: ResearchWorkflow | None = None,
    ) -> RunRecord | None: ...
    def list_runs(
        self,
        kind: str,
        project_id: UUID,
        limit: int,
        offset: int,
        *,
        workflow: ResearchWorkflow | None = None,
    ) -> list[RunRecord]:
        """Newest first. ``workflow`` narrows research runs to one kind of work."""
        ...

    def add_citations(self, run: RunRecord, citations: Sequence[CitationRecord]) -> None: ...
    def list_citations(self, run_id: UUID) -> list[CitationRecord]: ...
    def add_evaluation_run(self, run: EvaluationRun) -> None: ...
    def get_evaluation_run(self, run_id: UUID) -> EvaluationRun | None: ...


class ActivityLog(Protocol):
    """Audit trail and transactional outbox, written in the same transaction as the change."""

    def record(
        self,
        *,
        actor: Principal | None,
        action: str,
        object_type: str,
        object_id: UUID,
        workspace_id: UUID | None = None,
        project_id: UUID | None = None,
        before: Mapping[str, Any] | None = None,
        after: Mapping[str, Any] | None = None,
    ) -> UUID: ...


class GraphRepository(Protocol):
    """Canonical relationships and citations, entity merges, and the graph projection.

    The projection half is the graph-query port of ADR-009: callers see nodes, edges and
    neighbourhoods, never SQL, so another engine can implement it.
    """

    # ---------------------------------------------------------- relationships
    def derived_runs(self, paper_version_id: UUID) -> set[UUID]:
        """Extraction runs of the version whose relationships were already derived."""
        ...

    def add_relationships(self, relationships: Sequence[Relationship]) -> None: ...
    def get_relationship(
        self, workspace_id: UUID, relationship_id: UUID
    ) -> Relationship | None: ...
    def list_relationships(
        self,
        workspace_id: UUID,
        *,
        paper_version_ids: Collection[UUID] | None = None,
        ids: Collection[UUID] | None = None,
        unscoped: bool = False,
    ) -> list[Relationship]:
        """By version, by id, or (``unscoped``) those not read from any paper version."""
        ...

    def find_relationships(
        self,
        workspace_id: UUID,
        *,
        review_status: ReviewStatus | None,
        predicate: str | None,
        limit: int,
        offset: int,
    ) -> list[Relationship]:
        """Newest first, optionally only those in one review state or with one predicate."""
        ...

    def update_relationship_status(
        self, relationship: Relationship, status: ReviewStatus, reviewer_id: UUID | None
    ) -> Relationship | None:
        """Optimistic: None when the relationship changed since it was read."""
        ...

    def add_human_review(self, review: HumanReview) -> None: ...

    # -------------------------------------------------------------- citations
    def add_citations(
        self, citations: Sequence[Citation], mentions: Sequence[CitationMention]
    ) -> None: ...
    def citations_of(self, paper_version_ids: Collection[UUID]) -> list[Citation]: ...
    def citation_mentions(self, citation_ids: Collection[UUID]) -> dict[UUID, list[UUID]]: ...
    def unresolved_citations(self, workspace_id: UUID) -> list[Citation]: ...
    def resolve_citation(
        self, citation: Citation, paper_id: UUID, resolution: Mapping[str, Any]
    ) -> bool: ...
    def citing_papers(self, citation_ids: Collection[UUID]) -> set[UUID]: ...

    # --------------------------------------------------------------- entities
    def mentions_of(self, paper_version_ids: Collection[UUID]) -> list[MentionRef]: ...
    def aliases_of(self, entity_ids: Collection[UUID]) -> dict[UUID, list[str]]: ...
    def authors_of(self, paper_id: UUID) -> list[PaperAuthor]: ...
    def link_author(self, author_id: UUID, entity_id: UUID) -> None: ...
    def merged_entities(self, workspace_id: UUID) -> dict[UUID, UUID]:
        """Every merged entity of the workspace and the entity it was merged into."""
        ...

    def set_entity_status(
        self, entity: Entity, status: EntityStatus, merged_into_id: UUID | None
    ) -> Entity | None:
        """Optimistic: None when the entity changed since it was read."""
        ...

    def add_merge_event(self, event: EntityMergeEvent) -> None: ...
    def get_merge_event(self, workspace_id: UUID, event_id: UUID) -> EntityMergeEvent | None: ...
    def merge_events(self, workspace_id: UUID, entity_id: UUID) -> list[EntityMergeEvent]: ...
    def papers_touching(self, workspace_id: UUID, entity_ids: Collection[UUID]) -> set[UUID]:
        """Papers whose mentions, results or relationships involve one of the entities."""
        ...

    def entity_names(
        self, workspace_id: UUID, entity_types: Collection[EntityType] | None = None
    ) -> list[tuple[Entity, list[str]]]:
        """Active entities with their aliases."""
        ...

    # ------------------------------------------------------------- projection
    def lock(self, workspace_id: UUID) -> None:
        """Serialize writers of one workspace's projection until the transaction ends."""
        ...

    def projection(self, workspace_id: UUID) -> ProjectionVersion | None:
        """The current build of the graph projection."""
        ...

    def start_projection(self, projection: ProjectionVersion) -> None: ...
    def promote(self, projection: ProjectionVersion) -> None:
        """Make a finished build current; the previous one becomes stale."""
        ...

    def drop_projection_rows(self, projection_version_id: UUID) -> None: ...
    def write_paper(
        self,
        projection_version_id: UUID,
        paper_id: UUID | None,
        nodes: Sequence[GraphNode],
        edges: Sequence[GraphEdge],
    ) -> None:
        """Replace the edges built from one paper (None: from no paper) with these."""
        ...

    def prune_nodes(self, projection_version_id: UUID) -> int:
        """Remove nodes no edge touches, except paper and version nodes."""
        ...

    def update_edge_status(
        self, projection_version_id: UUID, relationship_id: UUID, status: ReviewStatus
    ) -> int: ...
    def get_nodes(
        self, projection_version_id: UUID, ids: Collection[UUID]
    ) -> dict[UUID, GraphNode]: ...
    def get_edges(
        self, projection_version_id: UUID, ids: Collection[UUID]
    ) -> dict[UUID, GraphEdge]: ...
    def find_nodes(
        self, projection_version_id: UUID, node_type: RefType, canonical_ids: Collection[UUID]
    ) -> dict[UUID, GraphNode]:
        """Nodes by the canonical record they stand for, keyed by canonical id."""
        ...

    def search_nodes(
        self,
        projection_version_id: UUID,
        *,
        text: str | None,
        node_type: RefType | None,
        entity_type: EntityType | None,
        paper_ids: Collection[UUID] | None,
        limit: int,
    ) -> list[GraphNode]: ...
    def edges_at(
        self,
        projection_version_id: UUID,
        node_ids: Collection[UUID],
        graph_filter: GraphFilter,
        limit: int,
    ) -> list[GraphEdge]:
        """Edges with one end in ``node_ids`` that the filter allows, at most ``limit``."""
        ...

    def all_nodes(self, projection_version_id: UUID) -> list[GraphNode]: ...
    def all_edges(self, projection_version_id: UUID) -> list[GraphEdge]: ...
    def counts(self, projection_version_id: UUID) -> dict[str, dict[str, int]]: ...
    def provenance_problems(self, projection_version_id: UUID) -> list[dict[str, Any]]:
        """Edges whose canonical source is missing or lacks the basis it claims (I4, I7)."""
        ...


class GraphRagRepository(Protocol):
    """Builds of the GraphRAG community index, with their communities and members (ADR-013)."""

    def lock(self, workspace_id: UUID) -> None:
        """Serialize writers of one workspace's index until the transaction ends."""
        ...

    def next_version(self, workspace_id: UUID) -> int: ...
    def add_index(self, index: GraphRagIndex) -> None: ...
    def update_index(self, index: GraphRagIndex) -> GraphRagIndex:
        """Store a build's new state; returns it as stored."""
        ...

    def get_index(self, workspace_id: UUID, index_id: UUID) -> GraphRagIndex | None: ...
    def current_index(self, workspace_id: UUID) -> GraphRagIndex | None: ...
    def active_build(self, workspace_id: UUID) -> GraphRagIndex | None:
        """The build that is requested or running, if any."""
        ...

    def list_indexes(self, workspace_id: UUID, limit: int) -> list[GraphRagIndex]:
        """Newest first."""
        ...

    def mark_stale(self, workspace_id: UUID, since: datetime) -> int:
        """Mark the current build stale unless it already is; returns the rows changed."""
        ...

    def builds_with_communities(self, workspace_id: UUID) -> list[UUID]:
        """Builds that still hold communities, newest first."""
        ...

    def add_communities(
        self, communities: Sequence[Community], members: Sequence[CommunityMember]
    ) -> None: ...
    def delete_communities(self, index_id: UUID) -> int: ...
    def list_communities(
        self,
        index_id: UUID,
        *,
        level: int | None,
        parent_id: UUID | None,
        text: str | None,
        limit: int,
        offset: int,
    ) -> list[Community]: ...
    def get_community(self, workspace_id: UUID, community_id: UUID) -> Community | None: ...
    def communities_by_id(
        self, workspace_id: UUID, community_ids: Collection[UUID]
    ) -> dict[UUID, Community]: ...
    def all_communities(self, index_id: UUID) -> list[Community]: ...
    def levels(self, index_id: UUID) -> dict[int, int]:
        """How many communities each level holds."""
        ...

    def members_of(self, community_ids: Collection[UUID]) -> dict[UUID, list[CommunityMember]]: ...
    def communities_holding(
        self, index_id: UUID, keys: Collection[NodeKey]
    ) -> dict[UUID, set[NodeKey]]:
        """Communities of the build that hold any of the nodes, with the nodes they hold."""
        ...


class AnalysisRepository(Protocol):
    """Conflict assessments, coverage records, hypotheses and their parts (ontology §3.8)."""

    # ------------------------------------------------------------- conflicts
    def lock_conflicts(self, project_id: UUID) -> None:
        """Serialize detection runs of one project until the transaction ends."""
        ...

    def add_conflict(self, assessment: ConflictAssessment) -> None: ...
    def get_conflict(self, project_id: UUID, assessment_id: UUID) -> ConflictAssessment | None: ...
    def current_conflict(self, project_id: UUID, pair_key: str) -> ConflictAssessment | None:
        """The current assessment of a pair, if it has one."""
        ...

    def current_pair_keys(self, project_id: UUID) -> set[str]:
        """Pairs that have a current assessment, decided or not."""
        ...

    def list_conflicts(
        self,
        project_id: UUID,
        *,
        status: ConflictStatus | None,
        conflict_type: ConflictType | None,
        origin: ConflictOrigin | None,
        side_id: UUID | None,
        limit: int,
        offset: int,
    ) -> list[ConflictAssessment]:
        """Current assessments, newest first. ``conflict_type`` matches the decided type or,
        before a decision, the proposed one."""
        ...

    def update_conflict(self, assessment: ConflictAssessment) -> ConflictAssessment | None:
        """Store the assessment unless someone changed it since it was read."""
        ...

    def replace_conflict(self, assessment: ConflictAssessment) -> bool:
        """Mark a current assessment as replaced unless someone changed it since it was read."""
        ...

    def conflict_history(self, project_id: UUID, assessment_id: UUID) -> list[ConflictAssessment]:
        """Every assessment of the same pair, oldest first."""
        ...

    def add_conflict_evidence(self, links: Sequence[ConflictEvidence]) -> None: ...
    def list_conflict_evidence(self, assessment_id: UUID) -> list[ConflictEvidence]: ...

    # -------------------------------------------------------------- coverage
    def add_coverage(self, record: CoverageRecord) -> None: ...
    def get_coverage(self, project_id: UUID, record_id: UUID) -> CoverageRecord | None: ...

    # ------------------------------------------------------------ hypotheses
    def add_hypothesis(self, hypothesis: Hypothesis) -> None: ...
    def get_hypothesis(self, project_id: UUID, hypothesis_id: UUID) -> Hypothesis | None: ...
    def list_hypotheses(
        self,
        project_id: UUID,
        *,
        status: HypothesisStatus | None,
        limit: int,
        offset: int,
    ) -> list[Hypothesis]: ...
    def update_hypothesis(self, hypothesis: Hypothesis) -> Hypothesis | None:
        """Store the hypothesis unless someone changed it since it was read."""
        ...

    def add_hypothesis_evidence(self, links: Sequence[HypothesisEvidence]) -> None: ...
    def list_hypothesis_evidence(self, hypothesis_id: UUID) -> list[HypothesisEvidence]: ...
    def delete_hypothesis_evidence(self, hypothesis_id: UUID, link_id: UUID) -> bool: ...
    def add_criterion(self, criterion: FalsificationCriterion) -> None: ...
    def list_criteria(self, hypothesis_id: UUID) -> list[FalsificationCriterion]: ...
    def delete_criterion(self, hypothesis_id: UUID, criterion_id: UUID) -> bool: ...
    def add_proposal(self, proposal: ExperimentProposal) -> None: ...
    def list_proposals(self, hypothesis_id: UUID) -> list[ExperimentProposal]: ...
    def delete_proposal(self, hypothesis_id: UUID, proposal_id: UUID) -> bool:
        """Delete a proposal with its baselines; criteria that named it keep no proposal."""
        ...

    def add_baselines(self, baselines: Sequence[ExperimentBaseline]) -> None: ...
    def list_baselines(self, proposal_ids: Collection[UUID]) -> list[ExperimentBaseline]: ...

    # --------------------------------------------------------------- reviews
    def add_review(self, review: HumanReview) -> None: ...
    def list_reviews(self, object_type: ReviewableType, object_id: UUID) -> list[HumanReview]: ...


class OverviewRepository(Protocol):
    def workspace_overview(self, workspace_id: UUID) -> WorkspaceOverview:
        """Counts of the workspace's records, for its overview page."""
        ...


class UnitOfWork(Protocol):
    @property
    def analysis(self) -> AnalysisRepository: ...
    @property
    def identity(self) -> IdentityRepository: ...
    @property
    def graph(self) -> GraphRepository: ...
    @property
    def graphrag(self) -> GraphRagRepository: ...
    @property
    def library(self) -> LibraryRepository: ...
    @property
    def claims(self) -> ClaimRepository: ...
    @property
    def ingestion(self) -> IngestionRepository: ...
    @property
    def extraction(self) -> ExtractionRepository: ...
    @property
    def retrieval(self) -> RetrievalRepository: ...
    @property
    def overview(self) -> OverviewRepository: ...
    @property
    def ai(self) -> AiSettingsRepository: ...
    @property
    def lifecycle(self) -> LifecycleRepository: ...
    @property
    def access(self) -> AccessRepository: ...
    @property
    def activity(self) -> ActivityLog: ...


class UnitOfWorkFactory(Protocol):
    def begin(self, tenant_id: UUID) -> AbstractContextManager[UnitOfWork]:
        """One transaction scoped to one tenant. Commits on success, rolls back on error."""
        ...


# ------------------------------------------------------------------------ outside world
class BlobStore(Protocol):
    """Object storage for document bytes and pipeline artifacts. Keys are derived by the
    backend and always begin with the owning tenant (SEC-TI-2). Every method raises
    UnavailableError when the store cannot be used, and a failed ``put`` leaves no object."""

    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None:
        """Remove an object that no record points at. Nothing happens when it is not there."""
        ...


class PaperSource(Protocol):
    """A public source of papers (arXiv): what it records about a paper, and its PDF."""

    def describe(self, arxiv_ids: Sequence[str]) -> dict[str, SourceRecord]:
        """The newest version of each paper the source knows, by identifier; identifiers it
        does not know are left out. Raises UnavailableError when the source cannot be used."""
        ...

    def fetch(self, record: SourceRecord, max_bytes: int) -> bytes:
        """The PDF of that version. Raises UnavailableError when it cannot be had, and
        PayloadTooLargeError when it is larger than ``max_bytes``."""
        ...


class DocumentParser(Protocol):
    @property
    def name(self) -> str: ...
    @property
    def version(self) -> str: ...
    @property
    def config_hash(self) -> str: ...
    def parse(self, data: bytes) -> ParsedDocument:
        """Parse untrusted bytes. Raises IngestionFailure with a failure class."""
        ...


class Extractor(Protocol):
    @property
    def identity(self) -> ExtractorIdentity: ...
    def extract(self, document: ParsedDocument, *, token_budget: int) -> ExtractionOutcome:
        """Propose items from the document. Raises IngestionFailure with a failure class."""
        ...


class SupportVerifier(Protocol):
    """Verification layer V3: an independent check that evidence supports a proposition."""

    @property
    def identity(self) -> VerifierIdentity: ...
    def check(
        self, questions: Sequence[SupportQuestion], *, budget: TokenBudget
    ) -> list[SupportVerdict]:
        """Raises IngestionFailure with a failure class when a provider fails or the budget
        cannot cover the next call."""
        ...


class CounterEvidenceJudge(Protocol):
    """Reads passages against a statement and names those that may contradict or qualify it
    (Evidence Policy rule C7). Every quote it returns is located by code before it is shown."""

    @property
    def identity(self) -> JudgeIdentity: ...
    def judge(
        self,
        statement: str,
        passages: Sequence[Passage],
        *,
        max_findings: int,
        budget: TokenBudget,
    ) -> CounterOutcome:
        """Raises IngestionFailure with a failure class when a provider fails or the budget
        cannot cover the call."""
        ...


class CommunityReporter(Protocol):
    """Writes the report of one community. A report is a guide to the community, never
    evidence: retrieval uses it to choose communities and cites only their evidence spans."""

    @property
    def identity(self) -> ReporterIdentity: ...
    def report(
        self,
        community: CommunityInput,
        evidence: Mapping[UUID, str],
        *,
        max_findings: int,
        budget: TokenBudget,
    ) -> ReportOutcome:
        """``evidence`` holds the text of the community's evidence spans, by span id.

        Raises IngestionFailure with a failure class when a provider fails or the budget cannot
        cover the call.
        """
        ...


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    job_id: UUID
    tenant_id: UUID
    workspace_id: UUID


@dataclass(frozen=True, slots=True)
class OutboxMessage:
    id: UUID
    tenant_id: UUID
    workspace_id: UUID | None
    event_type: str
    aggregate_type: str
    aggregate_id: UUID
    payload: Mapping[str, Any]
    attempts: int
    created_at: datetime


class OutboxDelivery(StrEnum):
    """How far the delivery of one outbox event to its projections is."""

    PENDING = "pending"
    # At least one delivery failed; the next one is scheduled.
    RETRYING = "retrying"
    DELIVERED = "delivered"
    # No attempt could deliver it; it stays undelivered until somebody queues it again.
    GIVEN_UP = "given_up"


class WorkQueue(Protocol):
    """Hands work to workers across tenants. Returns identifiers only; the work itself is then
    done in a tenant-scoped unit of work."""

    def claim_job(self, worker_id: str, lease_seconds: int) -> ClaimedJob | None: ...
    def claim_events(
        self, worker_id: str, limit: int, lease_seconds: int
    ) -> list[OutboxMessage]: ...
    def complete_event(self, event_id: UUID, worker_id: str, error: str | None) -> None: ...
    def fail_event(
        self, event_id: UUID, worker_id: str, error: str, *, transient: bool, max_attempts: int
    ) -> bool:
        """Record a failed delivery; True when the event is given up. A ``transient`` failure
        (a dependency is down) is repeated without limit and does not count as an attempt."""
        ...

    def extend_lease(self, job_id: UUID, worker_id: str, lease_seconds: int) -> bool:
        """Renew the lease of a job this worker holds. False when it no longer holds it."""
        ...

    def release(self, worker_id: str, *, interrupted: bool = False) -> int:
        """Free every job and event this worker still holds, so others can take them now.

        ``interrupted`` says that an earlier process of this name was killed while it held them.
        A job it was in the middle of then counts that as an attempt.
        """
        ...


# --------------------------------------------------------------------------- retrieval
class Embedder(Protocol):
    """Turns text into dense vectors. Its identity names the model and its version."""

    @property
    def identity(self) -> EmbedderIdentity: ...
    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]: ...
    def embed_query(self, text: str) -> tuple[float, ...]: ...


class ChunkIndex(Protocol):
    """The derived vector and keyword index (ADR-007). Every call names the tenant and
    workspace it works for, and the adapter filters on both, whatever else is asked."""

    @property
    def collection(self) -> str: ...
    def ensure(self) -> None:
        """Create the collection if it does not exist; refuse one with other dimensions."""
        ...

    def upsert(self, scope: IndexScope, points: Sequence[IndexPoint]) -> None: ...
    def search(self, scope: IndexScope, query: IndexQuery) -> list[IndexHit]: ...
    def chunk_ids(self, scope: IndexScope, paper_version_id: UUID | None = None) -> set[UUID]: ...
    def paper_vectors(
        self, scope: IndexScope, paper_version_ids: Collection[UUID]
    ) -> dict[UUID, tuple[float, ...]]:
        """The mean dense vector of the chunks of each paper version that has any."""
        ...

    def delete(self, scope: IndexScope, chunk_ids: Collection[UUID]) -> None: ...
    def purge(self, tenant_id: UUID, workspace_id: UUID | None) -> int:
        """Delete every point of a workspace, or of the tenant, also from collections of
        earlier embedding models (ADR-031); how many there were."""
        ...

    def count(self, tenant_id: UUID, workspace_id: UUID | None) -> int:
        """The points of a workspace, or of the tenant, in every collection."""
        ...

    def reachable(self) -> bool:
        """Whether the index answers. Must not raise."""
        ...


class Reranker(Protocol):
    @property
    def name(self) -> str: ...
    def scores(self, query: str, texts: Sequence[str]) -> list[float]:
        """One relevance score per text. Named for what it measures; never a probability."""
        ...


class QueryPlanner(Protocol):
    @property
    def name(self) -> str: ...
    def plan(
        self, question: str, papers: Sequence[PaperRef], default_mode: RetrievalMode
    ) -> QueryPlan: ...


class Synthesizer(Protocol):
    """Drafts an answer from passages. The draft is a proposal: code checks every quotation and
    number afterwards, and a different component checks support (Evidence Policy §7, C4)."""

    @property
    def identity(self) -> SynthesizerIdentity: ...
    def synthesize(
        self,
        question: str,
        passages: Sequence[Passage],
        *,
        max_statements: int,
        budget: TokenBudget,
    ) -> Draft:
        """Raises IngestionFailure with a failure class when a provider fails or the budget
        cannot cover the call."""
        ...


# --------------------------------------------------------------------------- model providers
class AiSettingsRepository(Protocol):
    """Stored provider keys and the model chosen for each task (tenant-scoped)."""

    def list_credentials(self, organization_id: UUID) -> list[ProviderCredential]: ...
    def get_credential(self, credential_id: UUID) -> ProviderCredential | None: ...
    def sealed_secret(self, credential_id: UUID) -> SealedSecret | None:
        """The sealed key of a credential; None when it has no key (a local endpoint)."""
        ...

    def add_credential(
        self, credential: ProviderCredential, sealed: SealedSecret | None
    ) -> None: ...

    def update_credential(
        self,
        credential: ProviderCredential,
        *,
        sealed: SealedSecret | None = None,
        replace_secret: bool = False,
    ) -> None:
        """Store the credential's metadata; its sealed key too when ``replace_secret``."""
        ...

    def delete_credential(self, credential_id: UUID) -> None: ...
    def list_sealed(self) -> list[tuple[ProviderCredential, SealedSecret]]:
        """Every credential of the tenant that has a key, for re-wrapping under a new master
        key."""
        ...

    def list_assignments(
        self, organization_id: UUID, workspace_id: UUID | None = None
    ) -> list[TaskAssignment]:
        """The organization's own choices and, when a workspace is given, that workspace's."""
        ...

    def set_assignment(self, assignment: TaskAssignment) -> None:
        """Insert or replace the choice for the assignment's task and scope."""
        ...

    def clear_assignment(
        self, organization_id: UUID, workspace_id: UUID | None, task: ModelTask
    ) -> bool: ...
    def assignments_using(self, credential_id: UUID) -> list[TaskAssignment]: ...


class CredentialCipher(Protocol):
    """Seals provider keys with envelope encryption under a master key kept outside the
    database. ``context`` is bound into the encryption (see ``secret_context``)."""

    @property
    def ready(self) -> bool:
        """False when the deployment has no master key, so keys cannot be stored."""
        ...

    def seal(self, secret: str, context: bytes) -> SealedSecret:
        """Raises UnavailableError when no master key is configured."""
        ...

    def open(self, sealed: SealedSecret, context: bytes) -> str:
        """Raises UnavailableError when the master key that sealed it is not configured, and
        InvariantViolationError when the sealed key was altered or belongs elsewhere."""
        ...

    def needs_rewrap(self, sealed: SealedSecret) -> bool:
        """True when the data key is wrapped by a master key other than the current one."""
        ...

    def rewrap(self, sealed: SealedSecret) -> SealedSecret:
        """The same sealed key with its data key wrapped by the current master key."""
        ...


@dataclass(frozen=True, slots=True)
class ModelEndpoint:
    """Where and with which key a provider is called. The key is never printed."""

    provider: ProviderId
    base_url: str | None
    api_key: str | None = field(repr=False)
    # The stored credential and its version, so clients can be cached and replaced; None for
    # the deployment's own key.
    credential_id: UUID | None = None
    version: int = 0


@dataclass(frozen=True, slots=True)
class ModelInfo:
    id: str
    name: str | None = None
    # Known to cost nothing (an OpenRouter :free model, a local model).
    free: bool = False
    context_window: int | None = None


class ProviderGateway(Protocol):
    """Talks to providers on behalf of the settings: checks endpoints, keys and model lists."""

    def check_base_url(self, provider: ProviderId, base_url: str | None) -> str | None:
        """The base URL to store for the provider: its own for a fixed provider, the given
        one (normalized) for an editable one. Raises InvalidInputError for a URL this
        deployment may not call."""
        ...

    def list_models(self, endpoint: ModelEndpoint) -> list[ModelInfo]:
        """The models the key can use. Raises ProviderCheckFailed when the provider refuses
        the key or cannot be reached."""
        ...


class TaskAdapterFactory(Protocol):
    """Builds the adapter of a task for a model reached through an endpoint."""

    def extractor(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> Extractor: ...
    def support_verifier(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> SupportVerifier: ...
    def synthesizer(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> Synthesizer: ...
    def counter_judge(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> CounterEvidenceJudge: ...
    def community_reporter(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> CommunityReporter: ...


class TaskModels(Protocol):
    """The adapters a workspace uses for each task, resolved when the work starts.

    Raises IngestionFailure (provider_error) when the model chosen for a task cannot be set up,
    for example because its credential was removed or its key cannot be opened.
    """

    def extraction(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Extractor, SupportVerifier | None]: ...
    def answering(
        self, tenant_id: UUID, workspace_id: UUID
    ) -> tuple[Synthesizer, SupportVerifier | None]: ...
    def counter_judge(self, tenant_id: UUID, workspace_id: UUID) -> CounterEvidenceJudge: ...
    def reporter(self, tenant_id: UUID, workspace_id: UUID) -> CommunityReporter | None: ...
