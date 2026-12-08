"""Claims, their evidence links and reviews (ontology §3.4, §5.1, §5.2)."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, replace
from datetime import datetime
from typing import Any
from uuid import UUID

from app.domain.common.errors import InvalidInputError, InvariantViolationError
from app.domain.common.ids import new_id
from app.domain.vocabulary import (
    ActorKind,
    ClaimType,
    EpistemicStatus,
    EvidenceRole,
    Origin,
    ReviewStatus,
    VerificationStatus,
    VerifierKind,
)


@dataclass(frozen=True, slots=True)
class Claim:
    """A proposition asserted, reported or inferred.

    The content of a claim never changes after it is created (decision OQ-4). A correction is a
    new claim that supersedes this one; only the review status and the supersession pointer move.
    """

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    project_id: UUID | None
    paper_version_id: UUID | None
    claim_type: ClaimType
    proposition: str
    epistemic_status: EpistemicStatus
    qualifiers: tuple[str, ...]
    origin: Origin
    review_status: ReviewStatus
    extraction_run_id: UUID | None
    superseded_by_id: UUID | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1
    condition_set_id: UUID | None = None

    @classmethod
    def create_by_human(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        claim_type: ClaimType,
        proposition: str,
        epistemic_status: EpistemicStatus,
        paper_version_id: UUID | None,
        project_id: UUID | None,
        qualifiers: Iterable[str] = (),
        created_at: datetime,
        created_by: UUID,
    ) -> Claim:
        text = proposition.strip()
        if not text:
            raise InvalidInputError("a claim needs a proposition")
        if epistemic_status is EpistemicStatus.SYSTEM_INFERRED:
            raise InvalidInputError(
                "system_inferred claims are created by the system, never by users"
            )
        if epistemic_status is EpistemicStatus.HUMAN_ASSERTED:
            # A researcher's own assertion is analysis, so it lives in a project (decision OQ-2).
            if project_id is None or paper_version_id is not None:
                raise InvalidInputError(
                    "a human_asserted claim belongs to a project and has no source paper version"
                )
        elif paper_version_id is None:
            raise InvalidInputError(
                f"a claim with epistemic status {epistemic_status.value} needs its paper version"
            )
        elif project_id is not None:
            raise InvalidInputError("a claim taken from a paper belongs to the workspace library")
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            paper_version_id=paper_version_id,
            claim_type=claim_type,
            proposition=text,
            epistemic_status=epistemic_status,
            qualifiers=tuple(q.strip() for q in qualifiers if q.strip()),
            origin=Origin.HUMAN_CREATED,
            review_status=ReviewStatus.PROPOSED,
            extraction_run_id=None,
            superseded_by_id=None,
            created_at=created_at,
            created_by=created_by,
        )

    @classmethod
    def create_extracted(
        cls,
        *,
        tenant_id: UUID,
        workspace_id: UUID,
        paper_version_id: UUID,
        extraction_run_id: UUID,
        claim_type: ClaimType,
        proposition: str,
        epistemic_status: EpistemicStatus,
        qualifiers: Iterable[str] = (),
        condition_set_id: UUID | None = None,
        created_at: datetime,
    ) -> Claim:
        """A claim proposed by an extraction run. It starts ``proposed`` like every item."""
        text = proposition.strip()
        if not text:
            raise InvalidInputError("a claim needs a proposition")
        if epistemic_status in {EpistemicStatus.SYSTEM_INFERRED, EpistemicStatus.HUMAN_ASSERTED}:
            raise InvalidInputError(
                f"an extracted claim cannot have epistemic status {epistemic_status.value}"
            )
        return cls(
            id=new_id(),
            tenant_id=tenant_id,
            workspace_id=workspace_id,
            project_id=None,
            paper_version_id=paper_version_id,
            claim_type=claim_type,
            proposition=text,
            epistemic_status=epistemic_status,
            qualifiers=tuple(q.strip() for q in qualifiers if q.strip()),
            origin=Origin.EXTRACTED,
            review_status=ReviewStatus.PROPOSED,
            extraction_run_id=extraction_run_id,
            superseded_by_id=None,
            created_at=created_at,
            created_by=None,
            condition_set_id=condition_set_id,
        )

    @property
    def requires_evidence_to_be_accepted(self) -> bool:
        """Invariant I1 applies to everything that is taken from a paper."""
        return self.paper_version_id is not None

    def with_status(self, status: ReviewStatus) -> Claim:
        return replace(self, review_status=status)


@dataclass(frozen=True, slots=True)
class ClaimEvidence:
    """Links a claim to an evidence span, with the state of its verification."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    claim_id: UUID
    evidence_span_id: UUID
    evidence_role: EvidenceRole
    verification_status: VerificationStatus
    verification_details: Mapping[str, Any]
    verifier_kind: VerifierKind | None
    verifier_id: str | None
    verifier_version: str | None
    checked_at: datetime | None
    created_at: datetime
    created_by: UUID | None
    row_version: int = 1

    @classmethod
    def create(
        cls,
        *,
        claim: Claim,
        evidence_span_id: UUID,
        evidence_role: EvidenceRole,
        created_at: datetime,
        created_by: UUID | None,
    ) -> ClaimEvidence:
        return cls(
            id=new_id(),
            tenant_id=claim.tenant_id,
            workspace_id=claim.workspace_id,
            claim_id=claim.id,
            evidence_span_id=evidence_span_id,
            evidence_role=evidence_role,
            verification_status=VerificationStatus.UNVERIFIED,
            verification_details={},
            verifier_kind=None,
            verifier_id=None,
            verifier_version=None,
            checked_at=None,
            created_at=created_at,
            created_by=created_by,
        )

    def decided_by_human(
        self, *, confirmed: bool, reviewer_id: UUID, note: str | None, at: datetime
    ) -> ClaimEvidence:
        """A reviewer read the span and decided whether it carries the claim (policy layer V4)."""
        status = (
            VerificationStatus.HUMAN_CONFIRMED if confirmed else VerificationStatus.HUMAN_REJECTED
        )
        details = dict(self.verification_details)
        details["V4"] = {
            "outcome": "passed" if confirmed else "failed",
            "note": note,
            "checked_at": at.isoformat(),
        }
        return replace(
            self,
            verification_status=status,
            verification_details=details,
            verifier_kind=VerifierKind.HUMAN,
            verifier_id=str(reviewer_id),
            verifier_version=None,
            checked_at=at,
        )


@dataclass(frozen=True, slots=True)
class ClaimReview:
    """One recorded change of a claim's review status."""

    id: UUID
    tenant_id: UUID
    workspace_id: UUID
    claim_id: UUID
    reviewer_id: UUID | None
    from_status: ReviewStatus
    to_status: ReviewStatus
    reason: str | None
    actor: ActorKind
    created_at: datetime
    created_by: UUID | None


# Ontology §5.2. The database enforces the same table with a trigger.
ALLOWED_TRANSITIONS: Mapping[ReviewStatus, frozenset[ReviewStatus]] = {
    ReviewStatus.PROPOSED: frozenset(
        {ReviewStatus.MACHINE_VERIFIED, ReviewStatus.HUMAN_VERIFIED, ReviewStatus.REJECTED}
    ),
    ReviewStatus.MACHINE_VERIFIED: frozenset({ReviewStatus.HUMAN_VERIFIED, ReviewStatus.DISPUTED}),
    ReviewStatus.HUMAN_VERIFIED: frozenset({ReviewStatus.DISPUTED}),
    ReviewStatus.DISPUTED: frozenset({ReviewStatus.HUMAN_VERIFIED, ReviewStatus.REJECTED}),
    ReviewStatus.REJECTED: frozenset({ReviewStatus.PROPOSED}),
}

# A verifier may accept what it checked and may raise a dispute (for example a failed locator).
# Everything else is a human decision.
_SYSTEM_TARGETS = frozenset({ReviewStatus.MACHINE_VERIFIED, ReviewStatus.DISPUTED})


def can_transition(current: ReviewStatus, target: ReviewStatus, actor: ActorKind) -> bool:
    if target not in ALLOWED_TRANSITIONS[current]:
        return False
    if actor is ActorKind.SYSTEM:
        return target in _SYSTEM_TARGETS
    return target is not ReviewStatus.MACHINE_VERIFIED


def has_accepting_evidence(claim: Claim, links: Iterable[tuple[ClaimEvidence, UUID]]) -> bool:
    """Invariant I1. ``links`` pairs each evidence link with the paper version of its span."""
    return any(
        link.evidence_role is EvidenceRole.SUPPORT
        and link.verification_status.counts_for_acceptance
        and span_paper_version_id == claim.paper_version_id
        for link, span_paper_version_id in links
    )


def require_acceptable(claim: Claim, links: Iterable[tuple[ClaimEvidence, UUID]]) -> None:
    if claim.requires_evidence_to_be_accepted and not has_accepting_evidence(claim, links):
        raise InvariantViolationError(
            "invariant I1: a claim taken from a paper can be accepted only with at least one "
            "supporting evidence span from the same paper version that has been confirmed"
        )
