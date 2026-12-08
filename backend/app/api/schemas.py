"""Request and response shapes of the HTTP API.

Tenant and user identifiers never appear in a request body: they come from the authenticated
session. Text that only the backend may compute (normalized text, content hashes, storage keys)
appears in responses only.
"""

from datetime import date, datetime
from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, StringConstraints

from app.domain.vocabulary import (
    AccessBasis,
    ActorKind,
    AssetKind,
    ClaimType,
    EpistemicStatus,
    EvidenceRole,
    Origin,
    PaperIdentifierScheme,
    ParseStatus,
    PublicationType,
    RecordStatus,
    RetractionStatus,
    ReviewStatus,
    Role,
    SpanKind,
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
    role: Role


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
    byte_size: Annotated[int, Field(gt=0)]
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
