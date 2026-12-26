"""Request and response shapes of the HTTP API.

Tenant and user identifiers never appear in a request body: they come from the authenticated
session. Text that only the backend may compute (normalized text, content hashes, storage keys)
appears in responses only.
"""

from datetime import date, datetime
from typing import Annotated, Any, Literal
from uuid import UUID

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
)

from app.api.json_limits import SmallObject
from app.domain.ai.models import ApiStyle, ChoiceKind, CredentialStatus, ModelTask, ProviderId
from app.domain.analysis.hypotheses import REVIEW_REQUIREMENTS
from app.domain.documents.locate import SpanNotice
from app.domain.graph.scene import SceneGranularity
from app.domain.identity.policy import Permission
from app.domain.research.counterevidence import Relation
from app.domain.research.models import AnswerStatus, SupportBasis
from app.domain.research.planning import Intent
from app.domain.research.routing import RetrievalPath
from app.domain.retrieval.models import RetrievalMode
from app.domain.vocabulary import (
    AccessBasis,
    ActorKind,
    AssetKind,
    ChunkType,
    ClaimType,
    ComparabilityLevel,
    ConditionValueSource,
    ConflictOrigin,
    ConflictSideType,
    ConflictStatus,
    ConflictType,
    EntityStatus,
    EntityType,
    EpistemicStatus,
    EvidenceRole,
    FailureClass,
    GraphRecordType,
    HypothesisOrigin,
    HypothesisStatus,
    IndexBuildStatus,
    IngestionState,
    MetricDirection,
    Origin,
    PaperIdentifierScheme,
    ParseStatus,
    Predicate,
    ProjectionStatus,
    ProposalStatus,
    PublicationType,
    QuestionKind,
    RecordStatus,
    RefType,
    RelationshipBasis,
    ReportKind,
    RetractionStatus,
    ReviewDecision,
    ReviewStatus,
    Role,
    RunStatus,
    SectionKind,
    SpanKind,
    ValueOrigin,
    VerificationStatus,
    VerifierKind,
    VersionKind,
    VersionSource,
)

Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
ShortText = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
LongText = Annotated[str, StringConstraints(min_length=1, max_length=4000)]
Sha256 = Annotated[str, StringConstraints(pattern=r"^[0-9a-fA-F]{64}$")]


class Request(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Problem(BaseModel):
    """Error body (RFC 9457 problem details, plus a stable machine-readable code)."""

    type: str = "about:blank"
    title: str
    status: int
    detail: str
    code: str


# ------------------------------------------------------------------------ identity
class RoleAssignment(BaseModel):
    organization_id: UUID
    organization_name: str
    role: Role
    # What the role allows in the organization's workspaces. The API checks every request
    # itself; clients use this only to offer the actions that will be allowed.
    permissions: list[Permission]


class Me(BaseModel):
    user_id: UUID
    tenant_id: UUID
    display_name: str
    roles: list[RoleAssignment]


class WorkspaceCreate(Request):
    organization_id: UUID
    name: Name


class Workspace(Response):
    id: UUID
    organization_id: UUID
    name: str
    status: RecordStatus
    created_at: datetime


class WorkspaceList(BaseModel):
    items: list[Workspace]


class WorkspaceOverview(Response):
    """How much a workspace holds, and what waits for people. Each map lists only the
    statuses that occur. Ingestion counts the latest job of each paper version; claims, results
    and relationships count current records; conflicts count current assessments."""

    papers: int
    paper_versions: int
    projects: int
    entities: int
    ingestion: dict[IngestionState, int]
    claims: dict[ReviewStatus, int]
    results: dict[ReviewStatus, int]
    relationships: dict[ReviewStatus, int]
    conflicts: dict[ConflictStatus, int]
    hypotheses: dict[HypothesisStatus, int]


class ProjectCreate(Request):
    name: Name
    description: Annotated[str, StringConstraints(max_length=4000)] | None = None
    research_focus: Annotated[str, StringConstraints(max_length=4000)] | None = None


class Project(Response):
    id: UUID
    workspace_id: UUID
    name: str
    description: str | None
    research_focus: str | None
    status: RecordStatus
    created_at: datetime


class ProjectList(BaseModel):
    items: list[Project]


# ------------------------------------------------------------------------- library
class PaperIdentifier(Response):
    scheme: PaperIdentifierScheme
    value: ShortText


class PaperCreate(Request):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]
    publication_type: PublicationType = PublicationType.OTHER
    venue: ShortText | None = None
    year: Annotated[int, Field(ge=1900, le=2200)] | None = None
    license: ShortText | None = None
    access_basis: AccessBasis = AccessBasis.UNKNOWN
    redistribution_allowed: bool = False
    identifiers: Annotated[list[PaperIdentifier], Field(max_length=20)] = []


class Paper(Response):
    id: UUID
    workspace_id: UUID
    title: str
    publication_type: PublicationType
    venue: str | None
    year: int | None
    retraction_status: RetractionStatus
    license: str | None
    access_basis: AccessBasis
    redistribution_allowed: bool
    identifiers: list[PaperIdentifier]
    created_at: datetime


class PaperList(BaseModel):
    items: list[Paper]


class PaperVersionCreate(Request):
    version_label: ShortText
    source: VersionSource
    version_kind: VersionKind = VersionKind.UNKNOWN
    released_at: date | None = None
    supersedes_version_id: UUID | None = None
    # Describes the primary file. Its bytes are uploaded by the ingestion pipeline.
    sha256: Sha256
    byte_size: Annotated[int, Field(gt=0, le=2**40)]
    media_type: ShortText = "application/pdf"
    page_count: Annotated[int, Field(gt=0, le=10000)] | None = None
    origin_url: Annotated[str, StringConstraints(max_length=2000)] | None = None
    asset_kind: AssetKind = AssetKind.PRIMARY_PDF


class DocumentAsset(Response):
    id: UUID
    asset_kind: AssetKind
    sha256: str
    byte_size: int
    media_type: str
    page_count: int | None
    origin_url: str | None


class PaperVersion(Response):
    id: UUID
    workspace_id: UUID
    paper_id: UUID
    version_label: str
    version_kind: VersionKind
    source: VersionSource
    released_at: date | None
    supersedes_version_id: UUID | None
    content_hash: str
    primary_asset: DocumentAsset | None = None
    created_at: datetime


class PaperVersionList(BaseModel):
    items: list[PaperVersion]


class PaperVersionSummary(BaseModel):
    """A version named the way people refer to it: its paper's title and its label."""

    id: UUID
    paper_id: UUID
    paper_title: str
    version_label: str
    version_kind: VersionKind
    retraction_status: RetractionStatus
    created_at: datetime


class PaperVersionSummaryList(BaseModel):
    items: list[PaperVersionSummary]


class ParseRunCreate(Request):
    parser_name: Name
    parser_version: Name
    status: ParseStatus = ParseStatus.SUCCEEDED
    parser_config_hash: Sha256 | None = None
    output_hash: Sha256 | None = None


class ParseRun(Response):
    id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    parser_name: str
    parser_version: str
    parser_config_hash: str | None
    output_hash: str | None
    status: ParseStatus
    page_coordinate_system: str
    page_count: int | None = None
    created_at: datetime


class BoundingBox(Response):
    page: Annotated[int, Field(ge=1)]
    x0: Annotated[float, Field(ge=0)]
    y0: Annotated[float, Field(ge=0)]
    x1: Annotated[float, Field(gt=0)]
    y1: Annotated[float, Field(gt=0)]


class CellRef(Response):
    row: Annotated[int, Field(ge=0)]
    column: Annotated[int, Field(ge=0)]


class EvidenceSpanCreate(Request):
    span_kind: SpanKind
    page_start: Annotated[int, Field(ge=1)]
    page_end: Annotated[int, Field(ge=1)]
    exact_text: Annotated[str, StringConstraints(min_length=1, max_length=20000)]
    char_start: Annotated[int, Field(ge=0)] | None = None
    char_end: Annotated[int, Field(gt=0)] | None = None
    table_id: UUID | None = None
    cell_refs: Annotated[list[CellRef], Field(min_length=1, max_length=500)] | None = None
    bounding_boxes: Annotated[list[BoundingBox], Field(max_length=200)] = []
    section_id: UUID | None = None


class EvidenceSpan(Response):
    id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    parse_run_id: UUID
    span_kind: SpanKind
    section_id: UUID | None
    page_start: int
    page_end: int
    char_start: int | None
    char_end: int | None
    table_id: UUID | None
    cell_refs: list[CellRef] | None
    bounding_boxes: list[BoundingBox]
    exact_text: str
    normalized_text: str
    content_hash: str
    created_at: datetime


class EvidenceSpanList(BaseModel):
    items: list[EvidenceSpan]


# -------------------------------------------------------------------------- claims
class ClaimEvidenceCreate(Request):
    evidence_span_id: UUID
    evidence_role: EvidenceRole = EvidenceRole.SUPPORT


class ClaimCreate(Request):
    claim_type: ClaimType
    proposition: LongText
    epistemic_status: EpistemicStatus
    paper_version_id: UUID | None = None
    project_id: UUID | None = None
    qualifiers: Annotated[list[ShortText], Field(max_length=20)] = []
    evidence: Annotated[list[ClaimEvidenceCreate], Field(max_length=50)] = []


class ClaimCorrection(Request):
    proposition: LongText
    claim_type: ClaimType | None = None
    epistemic_status: EpistemicStatus | None = None
    qualifiers: Annotated[list[ShortText], Field(max_length=20)] | None = None
    reason: Annotated[str, StringConstraints(max_length=2000)] | None = None


class EvidenceDecision(Request):
    confirmed: bool
    note: Annotated[str, StringConstraints(max_length=2000)] | None = None


class ClaimReviewCreate(Request):
    to_status: ReviewStatus
    reason: Annotated[str, StringConstraints(max_length=2000)] | None = None


class ClaimEvidence(Response):
    id: UUID
    evidence_span_id: UUID
    evidence_role: EvidenceRole
    verification_status: VerificationStatus
    verification_details: dict[str, Any]
    verifier_kind: VerifierKind | None
    verifier_id: str | None
    checked_at: datetime | None


class ClaimReview(Response):
    id: UUID
    reviewer_id: UUID | None
    actor: ActorKind
    from_status: ReviewStatus
    to_status: ReviewStatus
    reason: str | None
    created_at: datetime


class ClaimSummary(Response):
    id: UUID
    workspace_id: UUID
    project_id: UUID | None
    paper_version_id: UUID | None
    claim_type: ClaimType
    proposition: str
    epistemic_status: EpistemicStatus
    qualifiers: list[str]
    origin: Origin
    review_status: ReviewStatus
    # True for machine_verified and human_verified. Only accepted claims are shown as facts.
    accepted: bool
    superseded_by_id: UUID | None
    created_at: datetime


class Claim(ClaimSummary):
    evidence: list[ClaimEvidence]
    reviews: list[ClaimReview]


class ClaimList(BaseModel):
    items: list[ClaimSummary]


# ----------------------------------------------------------------------- ingestion
class IngestionJob(Response):
    id: UUID
    workspace_id: UUID
    paper_version_id: UUID
    asset_id: UUID
    state: IngestionState
    failed_stage: IngestionState | None
    failure_class: FailureClass | None
    attempt_count: int
    error: dict[str, Any] | None
    # Identifiers and summaries produced by the stages that have finished.
    stage_outputs: dict[str, Any]
    available_at: datetime
    finished_at: datetime | None
    created_at: datetime


class IngestionJobList(BaseModel):
    items: list[IngestionJob]


class Upload(BaseModel):
    paper_id: UUID
    version: PaperVersion
    # The job that ingests the file; for a file uploaded before, its latest job.
    job: IngestionJob | None
    # False when the same bytes were already in the workspace.
    created: bool


# ------------------------------------------------------------------------ documents
class DocumentSection(Response):
    id: UUID
    parent_section_id: UUID | None
    ordinal: int
    heading_text: str | None
    level: int
    section_kind: SectionKind
    page_start: int | None
    page_end: int | None


class DocumentTable(Response):
    id: UUID
    section_id: UUID | None
    label: str | None
    caption_text: str | None
    page: int | None
    bounding_box: dict[str, Any] | None
    cells: list[dict[str, Any]]


class DocumentFigure(Response):
    id: UUID
    section_id: UUID | None
    label: str | None
    caption_text: str | None
    page: int | None
    bounding_box: dict[str, Any] | None


class ParseRunList(BaseModel):
    items: list[ParseRun]


class DocumentStructure(BaseModel):
    parse_run: ParseRun
    sections: list[DocumentSection]
    tables: list[DocumentTable]
    figures: list[DocumentFigure]


class LocatorRule(Response):
    rule: str
    passed: bool
    reason: str | None


class SpanResolution(BaseModel):
    span: EvidenceSpan
    # True when every checked rule passed.
    resolved: bool
    rules: list[LocatorRule]
    # What to know about the page although the span resolves.
    notices: list[SpanNotice]


# ----------------------------------------------------------------------- extraction
class ExtractionRun(Response):
    id: UUID
    workspace_id: UUID
    parse_run_id: UUID
    provider: str
    model_name: str
    model_version: str | None
    prompt_name: str
    prompt_version: str
    schema_name: str
    schema_version: str
    config_hash: str
    status: RunStatus
    token_usage: dict[str, Any] | None
    cost_estimate_usd: float | None
    error: dict[str, Any] | None
    # What was proposed, located, verified and stored, and what could not be resolved.
    report: dict[str, Any] | None
    started_at: datetime | None
    finished_at: datetime | None
    created_at: datetime


class ExtractionRunList(BaseModel):
    items: list[ExtractionRun]


class EvidenceLink(Response):
    id: UUID
    evidence_span_id: UUID
    evidence_role: EvidenceRole
    verification_status: VerificationStatus
    verification_details: dict[str, Any]
    verifier_kind: VerifierKind | None
    verifier_id: str | None
    checked_at: datetime | None


class ResearchQuestion(Response):
    id: UUID
    paper_version_id: UUID
    question_text: str
    question_kind: QuestionKind
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    evidence: list[EvidenceLink]


class ResearchQuestionList(BaseModel):
    items: list[ResearchQuestion]


class EntityRef(Response):
    id: UUID
    entity_type: EntityType
    canonical_name: str


class Condition(Response):
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource
    evidence_span_id: UUID | None
    inference_basis: str | None


class Experiment(Response):
    id: UUID
    label: str
    review_status: ReviewStatus
    conditions: list[Condition]


class Result(Response):
    id: UUID
    paper_version_id: UUID
    experiment: Experiment
    subject: EntityRef | None
    metric: EntityRef | None
    value_text: str
    value_numeric: float | None
    unit: str | None
    direction: MetricDirection
    value_origin: ValueOrigin
    # Set by the numeric check (V2); None until it has run.
    value_matches_evidence: bool | None
    extraction_run_id: UUID | None
    origin: Origin
    review_status: ReviewStatus
    evidence: list[EvidenceLink]


class ResultList(BaseModel):
    items: list[Result]


class Comparability(BaseModel):
    """How a result compares with the table's reference result (Domain Specification §6)."""

    level: ComparabilityLevel
    metric_family: str
    same_metric: bool
    # Key conditions stated on both sides with different values.
    differing: list[str]
    # Key conditions not stated, only inferred, or not yet reviewed on at least one side.
    unconfirmed: list[str]
    # Other conditions stated on both sides with different values.
    non_key_differences: list[str]
    # Key conditions whose values differ where a side is only inferred. They do not decide the
    # level (only stated values do) but the two sides should not be read as agreeing.
    inferred_differences: list[str]
    # copied_baseline, conditions_unreviewed
    flags: list[str]


class ProjectResult(Result):
    paper_id: UUID
    paper_title: str
    version_label: str
    # Against the reference result; None for the reference itself or when none was chosen.
    comparability: Comparability | None


class MetricUsage(BaseModel):
    metric: EntityRef
    result_count: int


class ProjectResultTable(BaseModel):
    # Every metric used by the project's results, most used first.
    metrics: list[MetricUsage]
    # The metric the rows report; None when the project has no results.
    metric: EntityRef | None
    reference_result_id: UUID | None
    # Best value first, by the metric's direction; values without a number last.
    items: list[ProjectResult]


class Entity(Response):
    id: UUID
    entity_type: EntityType
    canonical_name: str
    description: str | None
    mention_count: int


class EntityList(BaseModel):
    items: list[Entity]


# ----------------------------------------------------------------- retrieval and answers
Question = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class SearchRequest(Request):
    query: Question
    # Forces one retrieval mode; without it the query plan chooses.
    mode: RetrievalMode | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)
    # Narrows the search to some of the project's papers. It can never widen it.
    paper_ids: list[UUID] | None = Field(default=None, max_length=200)
    # Adds the passages the knowledge graph connects to the papers and entities the query
    # names (configuration D). Off by default until the benchmark shows it helps.
    use_graph: bool = False
    # Runs exactly these paths besides text. Without it the router chooses among the paths
    # the deployment enables (RESEARCH_ROUTED_PATHS).
    paths: list[RetrievalPath] | None = Field(default=None, max_length=5)


class PlannedQuery(BaseModel):
    text: str
    paper_ids: list[UUID] | None


class QueryPlan(BaseModel):
    planner: str
    intent: Intent
    mode: RetrievalMode
    mentioned_papers: list[UUID]
    queries: list[PlannedQuery]


class Coverage(BaseModel):
    """What was searched (Evidence Policy §7, rule C6)."""

    corpus_snapshot_id: str
    papers_in_scope: int
    papers_indexed: int
    paper_versions_indexed: int


class SearchHit(BaseModel):
    rank: int
    # What the index measured for this passage. Not a probability that it is relevant.
    retrieval_score: float
    rerank_score: float | None
    chunk_id: UUID
    chunk_type: ChunkType
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    parse_run_id: UUID
    section: str | None
    section_kind: SectionKind | None
    page_start: int
    page_end: int
    char_start: int | None
    char_end: int | None
    table_id: UUID | None
    text: str


class GraphAnchor(BaseModel):
    type: str
    id: UUID
    name: str


class GraphLeads(BaseModel):
    """The papers and entities a query named, and what the graph connected to them."""

    linker: str | None = None
    anchors: list[GraphAnchor] = []
    papers: list[UUID] = []
    spans: int = 0
    chunks: int = 0
    skipped: str | None = None


class Routing(BaseModel):
    """Which retrieval paths ran for a question, and why (router-1)."""

    router: str
    paths: list[RetrievalPath]
    # What the rules chose for this question, whether or not those paths were enabled.
    proposed: list[RetrievalPath]
    reasons: dict[str, str]
    # Paths the caller asked for, and paths the router was allowed to add.
    required: list[RetrievalPath]
    enabled: list[RetrievalPath]


class ResultCondition(BaseModel):
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource


class ComparedResult(BaseModel):
    """A reported result with its conditions and its comparability with the best one."""

    result_id: UUID
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    subject: str | None
    value_text: str
    # Exact decimal text; null when the value is not a number.
    value_numeric: str | None
    unit: str | None
    direction: MetricDirection
    value_origin: ValueOrigin
    review_status: ReviewStatus
    # Whether the experiment holding the conditions was accepted (machine- or human-verified).
    conditions_accepted: bool
    conditions: list[ResultCondition]
    evidence_span_ids: list[UUID]
    # The row the others are compared with: the best value.
    reference: bool
    comparability: Comparability | None


class ResultComparison(BaseModel):
    """The results of one metric, best first. Computed by code, never by a model."""

    metric_id: UUID
    metric_name: str
    direction: MetricDirection
    reference_result_id: UUID | None
    rows: list[ComparedResult]
    # More rows were reported than are shown.
    truncated: bool


class StructuredResults(BaseModel):
    """Reported results the question is about (the structured path)."""

    version: str
    comparisons: list[ResultComparison]
    candidates: int | None = None
    # Why nothing was chosen: no_metric_or_setting_named, named_metric_not_reported, ...
    skipped: str | None = None
    # Named datasets or tasks that no result records; the rows were not narrowed by them.
    settings_not_recorded: list[str] = []


class ConsultedCommunity(BaseModel):
    id: UUID
    title: str
    level: int
    # Global search: how well the community's report matched the question (BM25).
    score: float | None = None
    # Local search: the names in the question that the community holds.
    anchors: list[str] = []


class CommunityLeads(BaseModel):
    """What GraphRAG local or global search consulted. Reports chose where to look; only
    the evidence spans of the communities' findings were searched."""

    path: RetrievalPath
    index_id: UUID | None = None
    index_version: int | None = None
    # The graph changed after this index was built.
    stale: bool = False
    communities: list[ConsultedCommunity] = []
    spans: int = 0
    chunks: int = 0
    skipped: str | None = None
    # Global search: report_match, or broadest when no report shared a word with the query.
    selection: str | None = None


class SearchResponse(BaseModel):
    retrieval_run_id: UUID
    mode: RetrievalMode
    plan: QueryPlan
    coverage: Coverage
    candidates_considered: int
    duplicates_removed: int
    reranker: str | None
    hits: list[SearchHit]
    routing: Routing | None = None
    # What graph retrieval found, when it ran.
    graph: GraphLeads | None = None
    structured: StructuredResults | None = None
    graphrag_local: CommunityLeads | None = None
    graphrag_global: CommunityLeads | None = None


class AskRequest(Request):
    question: Question
    mode: RetrievalMode | None = None
    top_k: int | None = Field(default=None, ge=1, le=50)
    paper_ids: list[UUID] | None = Field(default=None, max_length=200)
    # Runs exactly these paths besides text; without it the router chooses.
    paths: list[RetrievalPath] | None = Field(default=None, max_length=5)


class AnswerStatement(BaseModel):
    ordinal: int
    text: str
    basis: SupportBasis
    # Numbers of the citations that support this statement.
    citations: list[int]
    # Reported results whose value the statement states and whose evidence it cites; see
    # the answer's comparisons for their conditions and comparability.
    results: list[UUID] = []


class AnswerCitation(BaseModel):
    number: int
    span_id: UUID
    passage: str
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    retraction_status: RetractionStatus
    asset_id: UUID
    parse_run_id: UUID
    span_kind: SpanKind
    section: str | None
    page_start: int
    page_end: int
    exact_text: str
    # The cited text as a reader sees it; for table rows, with their column headers.
    display_text: str
    verification_status: VerificationStatus
    # Outcome of each check: quotation (V1), numbers (V2), support (V3), locator rules.
    layers: dict[str, Any]


class UnsupportedStatement(BaseModel):
    """Drafted but not shown as supported, with the reason (rule C4)."""

    text: str
    reasons: list[str]
    # The quotations that were found, as cited.
    quotes: list[str]
    # Citations that did not hold: the passage named and why.
    problems: list[dict[str, Any]]
    # Outcome of the number comparison (V2) and of the support check (V3), where they ran.
    numeric: dict[str, Any] | None
    support: dict[str, Any] | None


class AnswerCommunity(ConsultedCommunity):
    path: RetrievalPath
    index_version: int | None = None


class AnswerCoverage(Coverage):
    retrieval_mode: RetrievalMode
    queries: list[str]
    passages_considered: int
    # The retrieval paths that ran, and why each besides text was chosen.
    paths: list[RetrievalPath] = [RetrievalPath.TEXT]
    path_reasons: dict[str, str] = {}
    # Communities whose evidence was searched. Their reports are a guide and are never cited.
    communities: list[AnswerCommunity] = []
    limitations: list[str]


class AnswerUsage(BaseModel):
    input_tokens: int
    output_tokens: int
    cost_estimate_usd: str | None


class CounterFinding(BaseModel):
    """A located passage that may contradict or qualify a statement (rule C7)."""

    relation: Relation
    reason: str
    span_id: UUID
    passage: str
    paper_id: UUID
    paper_title: str
    paper_version_id: UUID
    version_label: str
    retraction_status: RetractionStatus
    section: str | None
    page_start: int
    page_end: int
    exact_text: str
    display_text: str


class CounterSearchOutcome(BaseModel):
    # The statement's ordinal in an answer; "statement" or "prediction" for a hypothesis.
    key: str
    statement: str
    # found or none_found; none_found carries the note that it covers the searched scope only.
    status: str
    note: str | None
    passages_considered: int
    findings: list[CounterFinding]
    # Findings dropped because their quote was not found in the passage named.
    unlocated: int


class CounterEvidence(BaseModel):
    """The counter-evidence section of an answer (requirement C4)."""

    # completed, failed, nothing_to_search or not_run
    status: str
    reason: str | None = None
    judge: dict[str, Any] | None = None
    scope: str | None = None
    papers_searched: int | None = None
    summary: str | None = None
    searches: list[CounterSearchOutcome] = []
    usage: AnswerUsage | None = None


class Answer(BaseModel):
    status: AnswerStatus
    # The supported statements with their citation numbers, as one text.
    text: str
    statements: list[AnswerStatement]
    citations: list[AnswerCitation]
    unsupported: list[UnsupportedStatement]
    note: str | None
    # Reported results the question is about, with conditions and comparability.
    comparisons: list[ResultComparison] = []
    # Passages of the same papers that may contradict or qualify a supported statement.
    counterevidence: CounterEvidence = CounterEvidence(
        status="not_run", reason="this answer was given before counter-evidence was searched"
    )
    coverage: AnswerCoverage
    usage: AnswerUsage


class RunFailure(BaseModel):
    failure_class: FailureClass
    message: str


class ResearchRun(BaseModel):
    id: UUID
    project_id: UUID
    status: RunStatus
    question: str
    created_at: datetime
    finished_at: datetime | None
    answer: Answer | None
    error: RunFailure | None
    # Models, prompts, index and settings the run used.
    versions: dict[str, Any]


class ResearchRunList(BaseModel):
    items: list[ResearchRun]


class SearchIndexStatus(BaseModel):
    collection: str
    projection_version: int | None
    projection_status: ProjectionStatus | None
    built_at: datetime | None
    chunks: int
    points: int
    missing_points: int
    orphan_points: int
    in_sync: bool


# ------------------------------------------------------------------- knowledge graph
class GraphNode(BaseModel):
    id: UUID
    node_type: RefType
    canonical_id: UUID
    label: str
    # The paper the node belongs to; null for an entity.
    paper_id: UUID | None
    properties: dict[str, Any]
    # Hops from where the traversal started, when the node came from one.
    depth: int | None = None


class GraphEdge(BaseModel):
    id: UUID
    # A predicate of the ontology (§4), or a structural one: HAS_VERSION, HAS_EXPERIMENT,
    # HAS_RESULT, RESULT_FOR, MENTIONS.
    predicate: str
    source_node_id: UUID
    target_node_id: UUID
    # Null for a structural edge, which restates a record and states nothing scientific.
    basis: RelationshipBasis | None
    review_status: ReviewStatus | None
    relationship_id: UUID | None
    citation_id: UUID | None
    record_type: GraphRecordType | None
    record_id: UUID | None
    paper_id: UUID | None
    qualifiers: dict[str, Any]
    evidence_span_ids: list[UUID]


class Subgraph(BaseModel):
    projection_version: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]
    # True when a limit cut the traversal short.
    truncated: bool


class GraphPath(BaseModel):
    length: int
    nodes: list[GraphNode]
    edges: list[GraphEdge]


class GraphPathList(BaseModel):
    projection_version: int
    paths: list[GraphPath]
    truncated: bool


class GraphNodeList(BaseModel):
    projection_version: int
    items: list[GraphNode]


class GraphStatus(BaseModel):
    projection_version: int | None
    projection_status: ProjectionStatus | None
    built_at: datetime | None
    # Projector, rule and reader versions, and the fingerprint of the last full build.
    details: dict[str, Any]
    node_counts: dict[str, int]
    edge_counts: dict[str, int]


class EntityPaper(BaseModel):
    paper: GraphNode
    predicates: list[str]
    evidence_span_ids: list[UUID]
    edges: list[GraphEdge]


class EntityPaperList(BaseModel):
    projection_version: int
    items: list[EntityPaper]


# ---------------------------------------------------------------- graph scene (ADR-028)
class SceneNode(BaseModel):
    """A node to draw. At research granularity only papers and entities are nodes."""

    # The graph node, as the other graph reads name it.
    id: UUID
    # paper, the entity type of an entity, or the record type (paper_version, result...).
    kind: str
    node_type: RefType
    canonical_id: UUID
    label: str
    paper_id: UUID | None
    # Publication year of a paper; null for anything else.
    year: int | None
    # A paper's year; a record's paper's year; an entity's earliest connected paper's year.
    first_year: int | None
    venue: str | None
    retracted: bool
    # Edges at the node in the whole slice, before focus and truncation.
    degree: int
    # Communities of the current GraphRAG build that hold the node, broadest level first.
    community_ids: list[UUID]


class SceneEdge(BaseModel):
    """The graph edges between two nodes with one predicate, folded into one line.

    ``graph_edge_ids`` names up to 50 of them (``weight`` says how many there are); the edge
    evidence endpoint resolves each to its canonical record and quoted evidence.
    """

    # The same two nodes and predicate give the same identifier within a graph build.
    id: UUID
    source: UUID
    target: UUID
    predicate: str
    # Restates a record (HAS_VERSION, MENTIONS...) rather than a scientific statement.
    structural: bool
    weight: int
    evidence_count: int
    # Statements only: how many folded edges have each review status. Empty if structural.
    review_statuses: dict[str, int]
    graph_edge_ids: list[UUID]


class SceneCommunity(BaseModel):
    id: UUID
    level: int
    title: str
    parent_id: UUID | None
    # Members among the nodes of the scene.
    size: int


class GraphScene(BaseModel):
    projection_version: int
    built_at: datetime | None
    granularity: SceneGranularity
    # The anchor of the focus node asked for: a result anchors to its paper at research
    # granularity.
    focus_node_id: UUID | None
    nodes: list[SceneNode]
    edges: list[SceneEdge]
    communities: list[SceneCommunity]
    community_index_version: int | None
    # The graph changed after the community index was built.
    community_index_stale: bool
    truncated: bool
    # Nodes and edges of the slice before truncation.
    total_nodes: int
    total_edges: int


class EvidenceQuote(BaseModel):
    span_id: UUID
    paper_version_id: UUID
    page_start: int
    page_end: int
    span_kind: SpanKind
    # The exact text, cut to 600 characters ("…" ends a cut quote).
    text: str
    truncated: bool


class GraphEdgeEvidence(BaseModel):
    edge: GraphEdge
    source: GraphNode
    target: GraphNode
    # One per evidence span of the edge (a citation's reference entry last), at most 10.
    quotes: list[EvidenceQuote]


class GraphEdgeEvidenceList(BaseModel):
    projection_version: int
    items: list[GraphEdgeEvidence]
    # Requested edges not in the current graph build or outside the caller's scope.
    missing: list[UUID]


class SemanticPoint(BaseModel):
    paper_id: UUID
    x: float
    y: float
    z: float


class SemanticLayout(BaseModel):
    """Three coordinates per paper from its text vectors, each axis scaled to [-1, 1].

    Nearness is nearness of vectors, never a finding. With ``lexical`` basis (the built-in
    hashing embedder) it means shared wording, not shared meaning.
    """

    embedder: str
    basis: Literal["lexical", "embedding"]
    # The fraction of the variance each axis keeps.
    explained_variance: list[float]
    papers_total: int
    points: list[SemanticPoint]
    skipped: str | None


class Relationship(BaseModel):
    id: UUID
    subject_type: RefType
    subject_id: UUID
    # The name of the record at each end, when it can be found; the identifiers always are.
    subject_label: str | None
    predicate: Predicate
    object_type: RefType
    object_id: UUID
    object_label: str | None
    qualifiers: dict[str, Any]
    basis: RelationshipBasis
    inference_rule: str | None
    inference_inputs: dict[str, Any] | None
    review_status: ReviewStatus
    reviewer_id: UUID | None
    origin: Origin
    extraction_run_id: UUID | None
    paper_version_id: UUID | None
    derivation: str | None
    created_at: datetime
    row_version: int
    evidence: list[EvidenceLink]


class RelationshipList(BaseModel):
    items: list[Relationship]


class RelationshipReview(Request):
    to_status: ReviewStatus
    reason: str | None = Field(default=None, max_length=2000)


class Citation(BaseModel):
    id: UUID
    citing_paper_version_id: UUID
    ordinal: int | None
    label: str | None
    raw_reference_text: str
    parsed_reference: dict[str, Any] | None
    resolved_paper_id: UUID | None
    # How the cited paper was found: by DOI, arXiv identifier or title.
    resolution: dict[str, Any] | None
    reference_entry_span_id: UUID | None
    # Sentences of the citing paper that cite this entry.
    mention_span_ids: list[UUID]


class CitationList(BaseModel):
    items: list[Citation]


Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2000)]


class EntityMergeRequest(Request):
    target_entity_id: UUID
    reason: Reason


class MergeRevertRequest(Request):
    reason: Reason


class EntityMergeEvent(Response):
    id: UUID
    source_entity_id: UUID
    target_entity_id: UUID
    reason: str
    reversible: bool
    # Set on the event that undoes an earlier merge.
    reverts_event_id: UUID | None
    created_at: datetime
    created_by: UUID | None


class EntitySummary(Response):
    id: UUID
    entity_type: EntityType
    canonical_name: str
    status: EntityStatus
    merged_into_id: UUID | None


class MergeCandidate(BaseModel):
    entity: EntitySummary
    other: EntitySummary
    # same_name, shared_alias:<key> or acronym
    reason: str


class MergeCandidateList(BaseModel):
    items: list[MergeCandidate]


class EntityHistory(BaseModel):
    entity: EntitySummary
    aliases: list[str]
    merges: list[EntityMergeEvent]


# -------------------------------------------------------------------------- GraphRAG
class GraphRagBuild(BaseModel):
    """One build of the community index, with what produced it and what it cost."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    version: int
    status: IndexBuildStatus
    projection_version_id: UUID | None
    configuration: dict[str, Any]
    # Adapter, community algorithm and reporter (model and prompt hash) of the build.
    versions: dict[str, Any]
    counts: dict[str, Any]
    # Model tokens and estimated cost of the reports; empty for extractive reports.
    usage: dict[str, Any]
    error: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    stale_since: datetime | None


class CommunityLevel(BaseModel):
    level: int
    communities: int


class GraphRagStatus(BaseModel):
    current: GraphRagBuild | None
    # The build that is waiting for the worker or running, if any.
    active: GraphRagBuild | None
    # The newest builds of any state, newest first.
    builds: list[GraphRagBuild]
    # The graph changed after the current build was made; it is served until replaced.
    stale: bool
    levels: list[CommunityLevel]


class GraphRagBuildRequest(BaseModel):
    build: GraphRagBuild
    # False when a build was already waiting or running; that build is returned.
    created: bool


class CommunityFinding(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    text: str
    relationship_ids: list[UUID]
    citation_ids: list[UUID]
    evidence_span_ids: list[UUID]
    paper_ids: list[UUID]


class CommunityRef(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    level: int
    title: str


class Community(BaseModel):
    """A group of papers and entities with a report about it. The report is a generated
    guide, not evidence: its findings point at the evidence spans to read."""

    model_config = ConfigDict(from_attributes=True)

    id: UUID
    index_id: UUID
    level: int
    parent_id: UUID | None
    ordinal: int
    title: str
    summary: str
    report_kind: ReportKind
    paper_count: int
    entity_count: int
    weight: float
    findings: list[CommunityFinding]


class CommunityList(BaseModel):
    index_id: UUID | None
    index_version: int | None
    items: list[Community]


class CommunityMember(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    node_type: str
    canonical_id: UUID
    label: str
    entity_type: str | None
    # The member's total link weight inside the community.
    weight: float


class CommunityDetail(Community):
    index_version: int
    members: list[CommunityMember]
    parent: CommunityRef | None
    children: list[CommunityRef]


# ------------------------------------------------------------------- conflict assessments
class VersionedRequest(Request):
    # The row version the change was made from; a newer one refuses the change (409).
    expected_version: int | None = Field(default=None, ge=1, le=2**31 - 1)


class ConflictSide(Request):
    type: ConflictSideType
    id: UUID


class ConflictOpenRequest(Request):
    side_a: ConflictSide
    side_b: ConflictSide


class ConflictAssessRequest(VersionedRequest):
    conflict_type: ConflictType
    decision: LongText
    rationale: LongText | None = None


class ConflictDismissRequest(VersionedRequest):
    rationale: LongText


class ConditionValue(BaseModel):
    value: str | None
    unit: str | None
    source: ConditionValueSource
    evidence_span_id: UUID | None = None


class ConditionRow(BaseModel):
    """One condition of the pair, as each side reports it."""

    key: str
    key_condition: bool
    a: ConditionValue | None
    b: ConditionValue | None
    # Matching rows: both sides were reviewed, so the match is confirmed.
    confirmed: bool | None = None
    # Unknown rows: both values were only inferred, and they differ.
    inferred_difference: bool | None = None


class AlternativeExplanation(BaseModel):
    kind: str
    text: str
    key: str | None = None
    evidence_span_ids: list[UUID] = []


class ConflictEvidence(BaseModel):
    id: UUID
    side: str
    evidence_role: EvidenceRole
    span_id: UUID
    paper_id: UUID | None
    paper_title: str | None
    version_label: str | None
    page_start: int | None
    page_end: int | None
    exact_text: str | None


class ConflictAssessment(BaseModel):
    id: UUID
    project_id: UUID
    side_a: ConflictSide
    side_b: ConflictSide
    origin: ConflictOrigin
    # What the rules propose; conflict_type is the reviewer's decision.
    proposed_type: ConflictType | None
    conflict_type: ConflictType | None
    matching_conditions: list[ConditionRow]
    differing_conditions: list[ConditionRow]
    unknown_conditions: list[ConditionRow]
    alternative_explanations: list[AlternativeExplanation]
    # The sides as they were analysed, the comparability and the rules that decided.
    analysis: dict[str, Any]
    status: ConflictStatus
    decision: str | None
    decision_rationale: str | None
    decided_by: UUID | None
    decided_at: datetime | None
    supersedes_id: UUID | None
    is_current: bool
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime | None
    row_version: int


class ConflictAssessmentDetail(ConflictAssessment):
    evidence: list[ConflictEvidence]
    # Assessments of the same pair, this one included.
    revisions: int


class ConflictAssessmentList(BaseModel):
    items: list[ConflictAssessment]


class ConflictDiscovery(BaseModel):
    rules: str
    results_considered: int
    claims_considered: int
    pairs_found: int
    already_assessed: int
    # More new pairs were found than one run writes; run discovery again for the rest.
    truncated: bool
    created: list[ConflictAssessment]


# --------------------------------------------------------------------------- gap analysis
class GapAnalysisRequest(Request):
    metric_id: UUID | None = None


class GapMention(BaseModel):
    chunk_id: UUID
    paper_id: UUID
    paper_title: str
    version_label: str
    section: str | None
    page_start: int
    page_end: int
    excerpt: str


class GapTextCheck(BaseModel):
    query: str
    # no_mention_found, or mentioned_without_result when a passage names both
    status: str
    passages_searched: int
    mentions: list[GapMention]


class GapBest(BaseModel):
    result_id: UUID
    subject: str
    value_text: str
    direction: MetricDirection


class CandidateGap(BaseModel):
    index: int
    subject_id: UUID
    subject: str
    setting: str
    metric_id: UUID
    metric: str
    subject_settings: list[str]
    subject_result_ids: list[UUID]
    other_subjects: list[str]
    setting_result_ids: list[UUID]
    best: GapBest | None
    text_check: GapTextCheck


class GapCounts(BaseModel):
    subjects: int
    settings: int
    metrics: int
    results: int
    papers_with_results: int
    filled_cells: int
    candidates: int
    truncated: bool


class GapScope(Coverage):
    papers_with_results: int
    external_sources: list[dict[str, Any]]


class GapAnalysisOutputs(BaseModel):
    rules: str
    metric: dict[str, Any] | None
    counts: GapCounts
    results_unplaced: int
    candidates: list[CandidateGap]
    note: str | None
    coverage_record_id: UUID
    scope: GapScope
    limitations: list[str]


class GapAnalysis(BaseModel):
    id: UUID
    project_id: UUID
    status: RunStatus
    created_at: datetime
    finished_at: datetime | None
    outputs: GapAnalysisOutputs | None
    error: RunFailure | None
    versions: dict[str, Any]


class GapAnalysisList(BaseModel):
    items: list[GapAnalysis]


# ----------------------------------------------------------------------------- hypotheses
Assumption = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=4000)]


class HypothesisCreate(Request):
    statement: LongText
    motivation: LongText | None = None
    null_hypothesis: LongText | None = None
    # Why no null hypothesis applies, when none does.
    null_not_applicable_reason: LongText | None = None
    assumptions: list[Assumption] = Field(default=[], max_length=20)
    predicted_observation: LongText | None = None
    feasibility: SmallObject = {}


class HypothesisUpdate(VersionedRequest):
    """Only the fields given change. Changing the statement or the prediction clears the
    counter-evidence search, which then has to be run again."""

    statement: LongText | None = None
    motivation: LongText | None = None
    null_hypothesis: LongText | None = None
    null_not_applicable_reason: LongText | None = None
    assumptions: list[Assumption] | None = Field(default=None, max_length=20)
    predicted_observation: LongText | None = None
    feasibility: SmallObject | None = None


class HypothesisEvidenceRequest(VersionedRequest):
    evidence_role: EvidenceRole
    # Exactly one of the three.
    evidence_span_id: UUID | None = None
    claim_id: UUID | None = None
    result_id: UUID | None = None
    note: LongText | None = None


class CriterionRequest(VersionedRequest):
    observable_outcome: LongText
    decision_rule: LongText
    experiment_proposal_id: UUID | None = None


class NamedItem(Request):
    name: Name
    version: ShortText | None = None
    protocol: ShortText | None = None


class PlannedConditionIn(Request):
    key: Annotated[str, StringConstraints(pattern=r"^(custom:)?[a-z][a-z0-9_]*$", max_length=80)]
    value_text: ShortText
    unit: Annotated[str, StringConstraints(strip_whitespace=True, max_length=50)] | None = None


class BaselineIn(Request):
    entity_id: UUID
    reported_result_id: UUID | None = None
    notes: LongText | None = None


class ProposalRequest(VersionedRequest):
    design_summary: LongText
    datasets: list[NamedItem] = Field(default=[], max_length=20)
    metrics: list[NamedItem] = Field(default=[], max_length=20)
    controls: list[Assumption] = Field(default=[], max_length=20)
    seeds: list[Annotated[int, Field(ge=0, le=2**31 - 1)]] = Field(default=[], max_length=50)
    compute_estimate: SmallObject = {}
    planned_conditions: list[PlannedConditionIn] = Field(default=[], max_length=20)
    baselines: list[BaselineIn] = Field(default=[], max_length=20)


class HypothesisReviewRequest(VersionedRequest):
    # approved accepts, rejected rejects, changes_requested sends it back to proposed.
    decision: ReviewDecision
    rationale: LongText | None = None


class DraftFromGapRequest(Request):
    gap_run_id: UUID
    candidate_index: int = Field(ge=0, le=10_000)


class DraftFromConflictRequest(Request):
    assessment_id: UUID


class Hypothesis(BaseModel):
    id: UUID
    project_id: UUID
    origin: HypothesisOrigin
    generating_run_id: UUID | None
    statement: str
    motivation: str | None
    null_hypothesis: str | None
    null_not_applicable_reason: str | None
    assumptions: list[str]
    predicted_observation: str | None
    coverage_record_id: UUID | None
    counterevidence_searched_at: datetime | None
    feasibility: dict[str, Any]
    # What a drafted hypothesis was drafted from.
    basis: dict[str, Any]
    status: HypothesisStatus
    created_at: datetime
    created_by: UUID | None
    updated_at: datetime | None
    row_version: int


class HypothesisList(BaseModel):
    items: list[Hypothesis]


class HypothesisEvidence(BaseModel):
    id: UUID
    evidence_role: EvidenceRole
    evidence_span_id: UUID | None
    claim_id: UUID | None
    result_id: UUID | None
    note: str | None
    # The span's text, the claim's proposition or the result, as a reader sees it.
    label: str | None
    paper_title: str | None
    version_label: str | None
    page_start: int | None
    page_end: int | None
    created_at: datetime


class FalsificationCriterion(Response):
    id: UUID
    observable_outcome: str
    decision_rule: str
    experiment_proposal_id: UUID | None
    created_at: datetime


class PlannedCondition(Response):
    key: str
    value_text: str | None
    unit: str | None
    value_source: ConditionValueSource


class ExperimentBaseline(BaseModel):
    id: UUID
    baseline_entity_id: UUID
    entity_name: str | None
    reported_result_id: UUID | None
    result_label: str | None
    # As computed when the baseline was added.
    comparability: ComparabilityLevel | None
    # Against the planned conditions, as the records stand now (requirement E3).
    comparison: Comparability | None
    notes: str | None


class ExperimentProposal(BaseModel):
    id: UUID
    design_summary: str
    datasets: list[dict[str, Any]]
    metrics: list[dict[str, Any]]
    controls: list[str]
    seeds: list[int]
    compute_estimate: dict[str, Any]
    status: ProposalStatus
    planned_conditions: list[PlannedCondition]
    baselines: list[ExperimentBaseline]
    created_at: datetime


class CoverageRecord(Response):
    """What was searched (invariant I8): scope, queries, modes, and what it leaves out."""

    id: UUID
    corpus_snapshot_id: str
    queries: list[str]
    retrieval_modes: list[str]
    external_sources: list[dict[str, Any]]
    papers_considered: int
    limitations: str
    created_at: datetime


class HumanReview(Response):
    id: UUID
    reviewer_id: UUID
    decision: ReviewDecision
    rationale: str | None
    created_at: datetime


class ReviewRequirement(BaseModel):
    key: str
    description: str


class HypothesisDetail(Hypothesis):
    evidence: list[HypothesisEvidence]
    criteria: list[FalsificationCriterion]
    proposals: list[ExperimentProposal]
    coverage: CoverageRecord | None
    reviews: list[HumanReview]
    # What review still needs; empty when the hypothesis can be submitted.
    missing_for_review: list[ReviewRequirement]


REVIEW_REQUIREMENT_TEXT = dict(REVIEW_REQUIREMENTS)


# ------------------------------------------------------------------------ model providers
class ModelProvider(BaseModel):
    """A provider whose key an organization can store."""

    id: ProviderId
    name: str
    description: str
    style: ApiStyle
    # The endpoint a fixed provider is called at; the default of an editable one.
    base_url: str | None
    base_url_editable: bool
    needs_key: bool
    # Offers free models or a free tier.
    free_tier: bool
    # Where to create a key.
    key_url: str | None


class ModelProviderList(BaseModel):
    items: list[ModelProvider]


class ProviderCredential(Response):
    """A stored provider key. The key itself is never returned: only its last characters."""

    id: UUID
    organization_id: UUID
    provider: ProviderId
    label: str
    base_url: str | None
    key_hint: str | None
    status: CredentialStatus
    # Rises whenever the key or the endpoint is replaced.
    version: int
    checked_at: datetime | None
    check_error: str | None
    created_at: datetime
    updated_at: datetime


CredentialLabel = Annotated[
    str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)
]
# Long enough for every provider's keys, which have some hundred characters at most.
ApiKey = Annotated[SecretStr, Field(max_length=4000)]
BaseUrl = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]


class CredentialCreate(Request):
    provider: ProviderId
    label: CredentialLabel
    # Write-only. Checked with the provider, then stored encrypted; never returned.
    api_key: ApiKey | None = None
    # Only for providers whose endpoint is editable (Ollama, an OpenAI-compatible endpoint).
    base_url: BaseUrl | None = None


class CredentialUpdate(Request):
    """Rename a credential, or replace its key or endpoint. Fields left out keep their value."""

    label: CredentialLabel | None = None
    api_key: ApiKey | None = None
    base_url: BaseUrl | None = None


class ModelOption(BaseModel):
    id: str
    name: str | None
    # Known to cost nothing: an OpenRouter :free model or a local one.
    free: bool
    context_window: int | None


class ModelOptionList(BaseModel):
    items: list[ModelOption]


class CheckedCredential(BaseModel):
    """A credential after the provider was asked about it, with the models the key can use."""

    credential: ProviderCredential
    models: list[ModelOption]


class TaskChoiceIn(Request):
    """``inherit`` removes the choice, so the task follows the level above."""

    kind: ChoiceKind | Literal["inherit"]
    credential_id: UUID | None = None
    model: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] | None = None
    max_output_tokens: Annotated[int, Field(ge=256, le=200_000)] | None = None


class TaskChoice(BaseModel):
    kind: ChoiceKind
    # None for the server's own configuration, which uses the deployment's key.
    credential_id: UUID | None
    provider: ProviderId | None
    model: str | None
    max_output_tokens: int | None


class TaskSetting(BaseModel):
    task: ModelTask
    name: str
    description: str
    # The choices a task accepts besides inheriting.
    kinds: list[ChoiceKind]
    # What the choice that is not a model is called.
    builtin_name: str
    organization: TaskChoice | None
    workspace: TaskChoice | None
    # What the deployment uses when neither the organization nor the workspace chose.
    server: TaskChoice
    effective: TaskChoice
    source: Literal["workspace", "organization", "server"]


class WorkspaceAiSettings(BaseModel):
    organization_id: UUID
    organization_name: str
    workspace_id: UUID
    # May store keys and set the organization's choices.
    can_manage_organization: bool
    # May override choices for this workspace.
    can_manage_workspace: bool
    # False when the server has no master key, so keys cannot be stored.
    key_storage_ready: bool
    credentials: list[ProviderCredential]
    tasks: list[TaskSetting]
