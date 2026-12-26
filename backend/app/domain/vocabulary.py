"""Controlled vocabularies of the scientific ontology.

Single source for every status and type list in docs/research/scientific-ontology.md. The
database CHECK constraints are generated from these enums, so the domain and the schema cannot
drift apart. Adding a value here requires a migration.
"""

from enum import StrEnum


# ------------------------------------------------------------------ identity
class Role(StrEnum):
    ORG_ADMIN = "org_admin"
    WORKSPACE_OWNER = "workspace_owner"
    RESEARCHER = "researcher"
    REVIEWER = "reviewer"
    VIEWER = "viewer"
    SYSTEM_OPERATOR = "system_operator"


class RecordStatus(StrEnum):
    ACTIVE = "active"
    SUSPENDED = "suspended"
    ARCHIVED = "archived"


# -------------------------------------------------------------- publications
class PublicationType(StrEnum):
    JOURNAL_ARTICLE = "journal_article"
    CONFERENCE_PAPER = "conference_paper"
    PREPRINT = "preprint"
    WORKSHOP_PAPER = "workshop_paper"
    TECHNICAL_REPORT = "technical_report"
    THESIS = "thesis"
    DATASET_PAPER = "dataset_paper"
    OTHER = "other"


class PaperIdentifierScheme(StrEnum):
    DOI = "doi"
    ARXIV_ID = "arxiv_id"
    OPENALEX_ID = "openalex_id"
    SEMANTIC_SCHOLAR_ID = "semantic_scholar_id"
    DBLP_KEY = "dblp_key"
    OTHER = "other"


class RetractionStatus(StrEnum):
    NONE = "none"
    EXPRESSION_OF_CONCERN = "expression_of_concern"
    CORRECTED = "corrected"
    RETRACTED = "retracted"
    UNKNOWN = "unknown"


class AccessBasis(StrEnum):
    OPEN = "open"
    UPLOADED_BY_USER = "uploaded_by_user"
    LICENSED = "licensed"
    UNKNOWN = "unknown"


class VersionKind(StrEnum):
    PREPRINT = "preprint"
    ACCEPTED_MANUSCRIPT = "accepted_manuscript"
    VERSION_OF_RECORD = "version_of_record"
    CORRECTION = "correction"
    RETRACTION_NOTICE = "retraction_notice"
    UNKNOWN = "unknown"


class VersionSource(StrEnum):
    ARXIV = "arxiv"
    PUBLISHER = "publisher"
    USER_UPLOAD = "user_upload"
    INSTITUTIONAL_REPOSITORY = "institutional_repository"
    OTHER = "other"


class AssetKind(StrEnum):
    PRIMARY_PDF = "primary_pdf"
    SUPPLEMENTARY_PDF = "supplementary_pdf"
    LATEX_SOURCE = "latex_source"
    HTML_RENDERING = "html_rendering"
    DATASET_CARD = "dataset_card"
    CODE_ARCHIVE = "code_archive"
    OTHER = "other"


class ParseStatus(StrEnum):
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PARTIAL = "partial"


class SectionKind(StrEnum):
    ABSTRACT = "abstract"
    INTRODUCTION = "introduction"
    RELATED_WORK = "related_work"
    METHOD = "method"
    EXPERIMENTS = "experiments"
    RESULTS = "results"
    DISCUSSION = "discussion"
    LIMITATIONS = "limitations"
    CONCLUSION = "conclusion"
    APPENDIX = "appendix"
    REFERENCES = "references"
    ACKNOWLEDGEMENTS = "acknowledgements"
    OTHER = "other"


# ------------------------------------------------------------------ evidence
class SpanKind(StrEnum):
    TEXT = "text"
    TABLE_CELL = "table_cell"
    TABLE_REGION = "table_region"
    FIGURE = "figure"
    FIGURE_CAPTION = "figure_caption"
    EQUATION = "equation"
    REFERENCE_ENTRY = "reference_entry"


class EvidenceRole(StrEnum):
    SUPPORT = "support"
    REFUTE = "refute"
    CONTEXT = "context"


class VerificationStatus(StrEnum):
    UNVERIFIED = "unverified"
    LOCATOR_VERIFIED = "locator_verified"
    SUPPORT_VERIFIED = "support_verified"
    FAILED = "failed"
    HUMAN_CONFIRMED = "human_confirmed"
    HUMAN_REJECTED = "human_rejected"

    @property
    def counts_for_acceptance(self) -> bool:
        """Invariant I1: only these link states can carry an accepted item."""
        return self in {VerificationStatus.SUPPORT_VERIFIED, VerificationStatus.HUMAN_CONFIRMED}


class VerifierKind(StrEnum):
    CODE = "code"
    MODEL = "model"
    HUMAN = "human"


# --------------------------------------------------------- extracted content
class Origin(StrEnum):
    EXTRACTED = "extracted"
    HUMAN_CREATED = "human_created"
    SYSTEM_INFERRED = "system_inferred"


class ReviewStatus(StrEnum):
    PROPOSED = "proposed"
    MACHINE_VERIFIED = "machine_verified"
    HUMAN_VERIFIED = "human_verified"
    DISPUTED = "disputed"
    REJECTED = "rejected"

    @property
    def is_accepted(self) -> bool:
        return self in {ReviewStatus.MACHINE_VERIFIED, ReviewStatus.HUMAN_VERIFIED}


class EpistemicStatus(StrEnum):
    MEASURED = "measured"
    AUTHOR_REPORTED = "author_reported"
    AUTHOR_INTERPRETED = "author_interpreted"
    SYSTEM_INFERRED = "system_inferred"
    HUMAN_ASSERTED = "human_asserted"


class ClaimType(StrEnum):
    CONTRIBUTION = "contribution"
    EMPIRICAL_FINDING = "empirical_finding"
    COMPARATIVE_FINDING = "comparative_finding"
    METHOD_PROPERTY = "method_property"
    NEGATIVE_RESULT = "negative_result"
    LIMITATION = "limitation"
    ASSUMPTION = "assumption"
    BACKGROUND = "background"
    FUTURE_WORK = "future_work"


class QuestionKind(StrEnum):
    PRIMARY = "primary"
    SECONDARY = "secondary"


class ConditionValueSource(StrEnum):
    STATED = "stated"
    STATED_ELSEWHERE = "stated_elsewhere"
    INFERRED = "inferred"
    NOT_REPORTED = "not_reported"
    # A condition of an experiment someone plans (an experiment proposal), not of a paper.
    PLANNED = "planned"


# --------------------------------------------------------------- experiments
class MetricDirection(StrEnum):
    HIGHER_IS_BETTER = "higher_is_better"
    LOWER_IS_BETTER = "lower_is_better"
    NOT_APPLICABLE = "not_applicable"


class ValueOrigin(StrEnum):
    OWN_MEASUREMENT = "own_measurement"
    COPIED_FROM_CITED_WORK = "copied_from_cited_work"
    REPRODUCED_BY_AUTHORS = "reproduced_by_authors"
    UNCLEAR = "unclear"


class UncertaintyKind(StrEnum):
    STD_DEV = "std_dev"
    STD_ERROR = "std_error"
    CONFIDENCE_INTERVAL = "confidence_interval"
    MIN_MAX = "min_max"
    NOT_REPORTED = "not_reported"


# ------------------------------------------------- entities and relationships
class EntityType(StrEnum):
    METHOD = "method"
    MODEL = "model"
    DATASET = "dataset"
    METRIC = "metric"
    TASK = "task"
    BENCHMARK = "benchmark"
    SOFTWARE = "software"
    HARDWARE = "hardware"
    RESEARCHER = "researcher"
    INSTITUTION = "institution"
    VENUE = "venue"


class EntityStatus(StrEnum):
    ACTIVE = "active"
    MERGED = "merged"
    DEPRECATED = "deprecated"


class AliasKind(StrEnum):
    ABBREVIATION = "abbreviation"
    SPELLING_VARIANT = "spelling_variant"
    FORMER_NAME = "former_name"
    OTHER = "other"


class RefType(StrEnum):
    """Kinds of object a relationship or conflict assessment may point at."""

    PAPER = "paper"
    PAPER_VERSION = "paper_version"
    ENTITY = "entity"
    CLAIM = "claim"
    EXPERIMENT = "experiment"
    RESULT = "result"


class Predicate(StrEnum):
    CITES = "CITES"
    AUTHORED_BY = "AUTHORED_BY"
    AFFILIATED_WITH = "AFFILIATED_WITH"
    PROPOSES = "PROPOSES"
    EXTENDS = "EXTENDS"
    VARIANT_OF = "VARIANT_OF"
    USES_DATASET = "USES_DATASET"
    EVALUATES_ON_TASK = "EVALUATES_ON_TASK"
    MEASURED_WITH = "MEASURED_WITH"
    COMPARES_AGAINST = "COMPARES_AGAINST"
    REPORTS = "REPORTS"
    INTRODUCES_DATASET = "INTRODUCES_DATASET"
    INTRODUCES_METRIC = "INTRODUCES_METRIC"
    RELATED_TO = "RELATED_TO"


class RelationshipBasis(StrEnum):
    EVIDENCE = "evidence"
    INFERENCE = "inference"
    HUMAN = "human"


class StructuralPredicate(StrEnum):
    """Graph edges that restate a canonical record rather than a scientific statement.

    Each one is read off a foreign key or a mention row, so it carries no basis and no review
    status of its own; the record it restates is its provenance (invariant I7).
    """

    HAS_VERSION = "HAS_VERSION"  # paper -> paper_version
    HAS_EXPERIMENT = "HAS_EXPERIMENT"  # paper_version -> experiment
    HAS_RESULT = "HAS_RESULT"  # experiment -> result
    RESULT_FOR = "RESULT_FOR"  # result -> entity: the method or model the value belongs to
    MENTIONS = "MENTIONS"  # paper_version -> entity: an entity mention with its span


class GraphRecordType(StrEnum):
    """Canonical records a structural graph edge can stand for."""

    PAPER_VERSION = "paper_version"
    EXPERIMENT = "experiment"
    RESULT = "result"
    ENTITY_MENTION = "entity_mention"


# ------------------------------------------------------------------ analysis
class ConflictType(StrEnum):
    DIRECT_EMPIRICAL = "direct_empirical"
    CONDITIONAL = "conditional"
    METHODOLOGICAL = "methodological"
    TERMINOLOGICAL = "terminological"
    DIFFERENT_SCOPE = "different_scope"
    STATISTICAL_UNCERTAINTY = "statistical_uncertainty"
    EXTRACTION_ARTIFACT = "extraction_artifact"
    INSUFFICIENT_EVIDENCE = "insufficient_evidence"
    NO_CONFLICT = "no_conflict"


class ConflictStatus(StrEnum):
    CANDIDATE = "candidate"
    UNDER_REVIEW = "under_review"
    ASSESSED = "assessed"
    DISMISSED = "dismissed"

    @property
    def is_final(self) -> bool:
        return self in (ConflictStatus.ASSESSED, ConflictStatus.DISMISSED)


class ConflictOrigin(StrEnum):
    # A researcher chose the two sides.
    HUMAN = "human"
    # The detection rules proposed the pair.
    SYSTEM_DETECTED = "system_detected"


class ConflictSideType(StrEnum):
    CLAIM = "claim"
    RESULT = "result"


class HypothesisOrigin(StrEnum):
    HUMAN = "human"
    SYSTEM_GENERATED = "system_generated"


class HypothesisStatus(StrEnum):
    DRAFT = "draft"
    PROPOSED = "proposed"
    UNDER_REVIEW = "under_review"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ARCHIVED = "archived"

    @property
    def is_editable(self) -> bool:
        """Content may change only before review; a reviewed text is never edited."""
        return self in (HypothesisStatus.DRAFT, HypothesisStatus.PROPOSED)


class ProposalStatus(StrEnum):
    DRAFT = "draft"
    PROPOSED = "proposed"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    ARCHIVED = "archived"


class ComparabilityLevel(StrEnum):
    COMPARABLE = "comparable"
    COMPARABLE_WITH_CAVEATS = "comparable_with_caveats"
    NOT_COMPARABLE = "not_comparable"


class ReviewDecision(StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"
    CHANGES_REQUESTED = "changes_requested"


# ------------------------------------------------- execution and governance
class IngestionState(StrEnum):
    UPLOADED = "UPLOADED"
    VALIDATING = "VALIDATING"
    PARSING = "PARSING"
    EXTRACTING = "EXTRACTING"
    VERIFYING = "VERIFYING"
    PERSISTING = "PERSISTING"
    INDEXING = "INDEXING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    NEEDS_REVIEW = "NEEDS_REVIEW"
    RETRY_PENDING = "RETRY_PENDING"
    CANCELLED = "CANCELLED"


class FailureClass(StrEnum):
    INVALID_INPUT = "invalid_input"
    PARSER_ERROR = "parser_error"
    EXTRACTION_SCHEMA_VIOLATION = "extraction_schema_violation"
    PROVIDER_ERROR = "provider_error"
    BUDGET_EXCEEDED = "budget_exceeded"
    TIMEOUT = "timeout"
    INTERNAL_ERROR = "internal_error"


class ResearchWorkflow(StrEnum):
    """What a research run did."""

    ANSWER = "answer"
    GAP_ANALYSIS = "gap_analysis"
    HYPOTHESIS_DRAFT = "hypothesis_draft"


class RunStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    CANCELLED = "cancelled"

    @property
    def is_finished(self) -> bool:
        return self is not RunStatus.RUNNING


class ActorKind(StrEnum):
    USER = "user"
    SYSTEM = "system"


class ProjectionStatus(StrEnum):
    BUILDING = "building"
    CURRENT = "current"
    STALE = "stale"
    FAILED = "failed"


class IndexBuildStatus(StrEnum):
    """States of one build of the GraphRAG community index."""

    REQUESTED = "requested"
    BUILDING = "building"
    CURRENT = "current"
    # A newer build replaced it. Its communities are kept for the most recent builds only.
    SUPERSEDED = "superseded"
    # Nothing in its inputs, configuration or versions differed from the current build.
    SKIPPED = "skipped"
    FAILED = "failed"

    @property
    def is_active(self) -> bool:
        return self in {IndexBuildStatus.REQUESTED, IndexBuildStatus.BUILDING}


class ReportKind(StrEnum):
    """Who wrote a community report: code from the graph, or a model."""

    EXTRACTIVE = "extractive"
    MODEL = "model"


class ChunkType(StrEnum):
    """What a retrieval chunk was cut from: running text, or one table with its caption."""

    TEXT = "text"
    TABLE = "table"


class ReviewableType(StrEnum):
    """Objects that can receive a generic human review record."""

    CLAIM = "claim"
    RESEARCH_QUESTION = "research_question"
    RESULT = "result"
    RELATIONSHIP = "relationship"
    ENTITY = "entity"
    CONFLICT_ASSESSMENT = "conflict_assessment"
    HYPOTHESIS = "hypothesis"
    EXPERIMENT_PROPOSAL = "experiment_proposal"


# --------------------------------------------------------------- export and deletion (ADR-031)
class DeletionKind(StrEnum):
    """What a deletion request removes."""

    PROJECT = "project"
    WORKSPACE = "workspace"
    TENANT = "tenant"


class DeletionOrigin(StrEnum):
    """Who asked: a person through the API, an operator, or the re-application after a restore."""

    USER = "user"
    OPERATOR = "operator"
    REAPPLY = "reapply"


class DeletionState(StrEnum):
    # Waiting for the grace period to end. The only state that can be cancelled.
    PENDING = "pending"
    CANCELLED = "cancelled"
    RUNNING = "running"
    COMPLETED = "completed"

    @property
    def is_active(self) -> bool:
        return self in {DeletionState.PENDING, DeletionState.RUNNING}


class DeletionStep(StrEnum):
    """The steps of a running deletion, in order. An interrupted run resumes at its step."""

    STOP = "stop"
    FILES = "files"
    VECTORS = "vectors"
    ROWS = "rows"
    VERIFY = "verify"


class ExportState(StrEnum):
    REQUESTED = "requested"
    RUNNING = "running"
    READY = "ready"
    FAILED = "failed"
    # Its file was deleted; the record of the export stays for a while.
    EXPIRED = "expired"
