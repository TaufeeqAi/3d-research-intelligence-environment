from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, status

from app.api import schemas
from app.api.dependencies import ClaimsDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.application.claims.service import ClaimRecord, CorrectClaim, CreateClaim, EvidenceInput
from app.domain.claims import models
from app.domain.vocabulary import ReviewStatus

router = APIRouter(
    route_class=GuardedRoute,
    prefix="/workspaces/{workspace_id}/claims",
    tags=["claims"],
    responses=ERROR_RESPONSES,
)


def _summary(claim: models.Claim) -> dict[str, object]:
    return {
        "id": claim.id,
        "workspace_id": claim.workspace_id,
        "project_id": claim.project_id,
        "paper_version_id": claim.paper_version_id,
        "claim_type": claim.claim_type,
        "proposition": claim.proposition,
        "epistemic_status": claim.epistemic_status,
        "qualifiers": list(claim.qualifiers),
        "origin": claim.origin,
        "review_status": claim.review_status,
        "accepted": claim.review_status.is_accepted,
        "superseded_by_id": claim.superseded_by_id,
        "created_at": claim.created_at,
    }


def _claim_out(record: ClaimRecord) -> schemas.Claim:
    return schemas.Claim.model_validate(
        {
            **_summary(record.claim),
            "evidence": [schemas.ClaimEvidence.model_validate(link) for link in record.evidence],
            "reviews": [schemas.ClaimReview.model_validate(review) for review in record.reviews],
        }
    )


@router.post("", operation_id="createClaim", status_code=status.HTTP_201_CREATED)
def create_claim(
    workspace_id: UUID, body: schemas.ClaimCreate, principal: PrincipalDep, claims: ClaimsDep
) -> schemas.Claim:
    """Record a claim. It starts as proposed, whatever evidence is attached."""
    record = claims.create_claim(
        principal,
        workspace_id,
        CreateClaim(
            claim_type=body.claim_type,
            proposition=body.proposition,
            epistemic_status=body.epistemic_status,
            paper_version_id=body.paper_version_id,
            project_id=body.project_id,
            qualifiers=body.qualifiers,
            evidence=[
                EvidenceInput(item.evidence_span_id, item.evidence_role) for item in body.evidence
            ],
        ),
    )
    return _claim_out(record)


@router.get("", operation_id="listClaims")
def list_claims(
    workspace_id: UUID,
    principal: PrincipalDep,
    claims: ClaimsDep,
    paper_version_id: UUID | None = None,
    project_id: UUID | None = None,
    include_papers: Annotated[
        bool,
        Query(
            description="With project_id, also the current claims of the project's papers "
            "(latest versions, without superseded or rejected claims): the claims a conflict "
            "assessment or a hypothesis of the project can use."
        ),
    ] = False,
    review_status: ReviewStatus | None = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0, le=MAX_OFFSET)] = 0,
) -> schemas.ClaimList:
    """Claims of the workspace library, or of one project when ``project_id`` is given."""
    found = claims.list_claims(
        principal,
        workspace_id,
        paper_version_id=paper_version_id,
        project_id=project_id,
        include_papers=include_papers,
        review_status=review_status,
        limit=limit,
        offset=offset,
    )
    return schemas.ClaimList(
        items=[schemas.ClaimSummary.model_validate(_summary(claim)) for claim in found]
    )


@router.get("/{claim_id}", operation_id="getClaim")
def get_claim(
    workspace_id: UUID, claim_id: UUID, principal: PrincipalDep, claims: ClaimsDep
) -> schemas.Claim:
    return _claim_out(claims.get_claim(principal, workspace_id, claim_id))


@router.post(
    "/{claim_id}/evidence", operation_id="addClaimEvidence", status_code=status.HTTP_201_CREATED
)
def add_claim_evidence(
    workspace_id: UUID,
    claim_id: UUID,
    body: schemas.ClaimEvidenceCreate,
    principal: PrincipalDep,
    claims: ClaimsDep,
) -> schemas.Claim:
    record = claims.add_evidence(
        principal,
        workspace_id,
        claim_id,
        EvidenceInput(body.evidence_span_id, body.evidence_role),
    )
    return _claim_out(record)


@router.post("/{claim_id}/evidence/{link_id}/decision", operation_id="decideClaimEvidence")
def decide_claim_evidence(
    workspace_id: UUID,
    claim_id: UUID,
    link_id: UUID,
    body: schemas.EvidenceDecision,
    principal: PrincipalDep,
    claims: ClaimsDep,
) -> schemas.Claim:
    """A reviewer confirms or rejects that the span supports the claim."""
    record = claims.decide_evidence(
        principal, workspace_id, claim_id, link_id, confirmed=body.confirmed, note=body.note
    )
    return _claim_out(record)


@router.post("/{claim_id}/reviews", operation_id="reviewClaim")
def review_claim(
    workspace_id: UUID,
    claim_id: UUID,
    body: schemas.ClaimReviewCreate,
    principal: PrincipalDep,
    claims: ClaimsDep,
) -> schemas.Claim:
    """Move a claim through the review lifecycle. Accepting needs confirmed evidence."""
    record = claims.review(
        principal, workspace_id, claim_id, to_status=body.to_status, reason=body.reason
    )
    return _claim_out(record)


@router.post(
    "/{claim_id}/corrections", operation_id="correctClaim", status_code=status.HTTP_201_CREATED
)
def correct_claim(
    workspace_id: UUID,
    claim_id: UUID,
    body: schemas.ClaimCorrection,
    principal: PrincipalDep,
    claims: ClaimsDep,
) -> schemas.Claim:
    """Replace a claim with a corrected version. The original is kept, never edited."""
    record = claims.correct(
        principal,
        workspace_id,
        claim_id,
        CorrectClaim(
            proposition=body.proposition,
            claim_type=body.claim_type,
            epistemic_status=body.epistemic_status,
            qualifiers=body.qualifiers,
            reason=body.reason,
        ),
    )
    return _claim_out(record)
