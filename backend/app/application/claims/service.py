"""Claims with their evidence and review history.

In this milestone claims are entered by people. The rules they obey are the ones extraction will
have to obey later: nothing taken from a paper is accepted without confirmed evidence from the
same paper version, and nothing is edited in place.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.analysis.sides import project_scope
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.claims.models import (
    Claim,
    ClaimEvidence,
    ClaimReview,
    can_transition,
    has_accepting_evidence,
    require_acceptable,
)
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.vocabulary import (
    ActorKind,
    ClaimType,
    EpistemicStatus,
    EvidenceRole,
    ReviewStatus,
)

_STALE = "the claim was changed by someone else; read it again and retry"
_REASON_REQUIRED = frozenset({ReviewStatus.REJECTED, ReviewStatus.DISPUTED})


@dataclass(frozen=True, slots=True)
class EvidenceInput:
    evidence_span_id: UUID
    evidence_role: EvidenceRole = EvidenceRole.SUPPORT


@dataclass(frozen=True, slots=True)
class CreateClaim:
    claim_type: ClaimType
    proposition: str
    epistemic_status: EpistemicStatus
    paper_version_id: UUID | None = None
    project_id: UUID | None = None
    qualifiers: Sequence[str] = ()
    evidence: Sequence[EvidenceInput] = ()


@dataclass(frozen=True, slots=True)
class CorrectClaim:
    proposition: str
    claim_type: ClaimType | None = None
    epistemic_status: EpistemicStatus | None = None
    qualifiers: Sequence[str] | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class ClaimRecord:
    claim: Claim
    evidence: list[ClaimEvidence] = field(default_factory=list)
    reviews: list[ClaimReview] = field(default_factory=list)


def claim_snapshot(claim: Claim, evidence: Sequence[ClaimEvidence]) -> dict[str, Any]:
    return {
        "claim_type": claim.claim_type.value,
        "proposition": claim.proposition,
        "epistemic_status": claim.epistemic_status.value,
        "qualifiers": list(claim.qualifiers),
        "origin": claim.origin.value,
        "review_status": claim.review_status.value,
        "paper_version_id": str(claim.paper_version_id) if claim.paper_version_id else None,
        "project_id": str(claim.project_id) if claim.project_id else None,
        "superseded_by_id": str(claim.superseded_by_id) if claim.superseded_by_id else None,
        "evidence": [
            {
                "id": str(link.id),
                "evidence_span_id": str(link.evidence_span_id),
                "evidence_role": link.evidence_role.value,
                "verification_status": link.verification_status.value,
            }
            for link in evidence
        ],
    }


class ClaimService:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._clock = clock

    # ------------------------------------------------------------------------ read
    def get_claim(self, principal: Principal, workspace_id: UUID, claim_id: UUID) -> ClaimRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return self._record(uow, self._claim(uow, workspace_id, claim_id))

    def list_claims(
        self,
        principal: Principal,
        workspace_id: UUID,
        *,
        paper_version_id: UUID | None = None,
        project_id: UUID | None = None,
        include_papers: bool = False,
        review_status: ReviewStatus | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[Claim]:
        """Claims of the workspace library, of one paper version, or of one project.

        With ``include_papers`` a project's list also holds the current claims of its papers
        (the latest version of each), without superseded or rejected ones: the claims a
        conflict assessment or a hypothesis of the project can use.
        """
        check_page(limit, offset)
        if include_papers and (project_id is None or paper_version_id is not None):
            raise InvalidInputError("include_papers needs project_id and no paper_version_id")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            if include_papers and project_id is not None:
                scope = project_scope(uow, workspace_id, project_id)
                return uow.claims.claims_in_scope(
                    workspace_id,
                    project_id,
                    scope.version_ids,
                    review_status=review_status,
                    limit=limit,
                    offset=offset,
                )
            return uow.claims.list_claims(
                workspace_id,
                paper_version_id=paper_version_id,
                project_id=project_id,
                review_status=review_status,
                limit=limit,
                offset=offset,
            )

    # ---------------------------------------------------------------------- create
    def create_claim(
        self, principal: Principal, workspace_id: UUID, command: CreateClaim
    ) -> ClaimRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            now = self._clock()
            claim = Claim.create_by_human(
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                claim_type=command.claim_type,
                proposition=command.proposition,
                epistemic_status=command.epistemic_status,
                paper_version_id=command.paper_version_id,
                project_id=command.project_id,
                qualifiers=command.qualifiers,
                created_at=now,
                created_by=principal.user_id,
            )
            if (
                claim.paper_version_id is not None
                and uow.library.get_version(workspace_id, claim.paper_version_id) is None
            ):
                raise NotFoundError("paper version", claim.paper_version_id)
            if (
                claim.project_id is not None
                and uow.identity.get_project(workspace_id, claim.project_id) is None
            ):
                raise NotFoundError("project", claim.project_id)

            uow.claims.add_claim(claim)
            links = self._link(uow, principal, claim, command.evidence)
            uow.claims.add_snapshot(
                claim, "created", claim_snapshot(claim, links), principal.user_id
            )
            uow.activity.record(
                actor=principal,
                action="claim.created",
                object_type="claim",
                object_id=claim.id,
                workspace_id=workspace.id,
                project_id=claim.project_id,
                after=claim_snapshot(claim, links),
            )
            return ClaimRecord(claim, links)

    def add_evidence(
        self, principal: Principal, workspace_id: UUID, claim_id: UUID, evidence: EvidenceInput
    ) -> ClaimRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            claim = self._claim(uow, workspace_id, claim_id)
            self._require_current(claim)
            (link,) = self._link(uow, principal, claim, [evidence])
            uow.activity.record(
                actor=principal,
                action="claim.evidence_linked",
                object_type="claim",
                object_id=claim.id,
                workspace_id=workspace_id,
                project_id=claim.project_id,
                after={
                    "evidence_link_id": str(link.id),
                    "evidence_span_id": str(link.evidence_span_id),
                    "evidence_role": link.evidence_role.value,
                },
            )
            return self._record(uow, claim)

    # ---------------------------------------------------------------------- review
    def decide_evidence(
        self,
        principal: Principal,
        workspace_id: UUID,
        claim_id: UUID,
        link_id: UUID,
        *,
        confirmed: bool,
        note: str | None = None,
    ) -> ClaimRecord:
        """A reviewer states whether a span really carries the claim (policy layer V4).

        Rejecting the last confirmed support of an accepted claim puts the claim in dispute, so
        an accepted claim is never left standing without evidence.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            claim = self._claim(uow, workspace_id, claim_id)
            link = uow.claims.get_evidence(claim.id, link_id)
            if link is None:
                raise NotFoundError("evidence link", link_id)
            now = self._clock()
            decided = link.decided_by_human(
                confirmed=confirmed, reviewer_id=principal.user_id, note=note, at=now
            )
            if not uow.claims.save_verification(decided):
                raise ConflictError(_STALE)
            uow.activity.record(
                actor=principal,
                action="claim.evidence_verified",
                object_type="claim",
                object_id=claim.id,
                workspace_id=workspace_id,
                project_id=claim.project_id,
                before={"verification_status": link.verification_status.value},
                after={
                    "evidence_link_id": str(link.id),
                    "verification_status": decided.verification_status.value,
                },
            )
            if (
                claim.review_status.is_accepted
                and claim.requires_evidence_to_be_accepted
                and not has_accepting_evidence(claim, self._links_with_versions(uow, claim))
            ):
                claim = self._transition(
                    uow,
                    principal,
                    claim,
                    ReviewStatus.DISPUTED,
                    "the supporting evidence was rejected by a reviewer",
                )
            return self._record(uow, claim)

    def review(
        self,
        principal: Principal,
        workspace_id: UUID,
        claim_id: UUID,
        *,
        to_status: ReviewStatus,
        reason: str | None = None,
    ) -> ClaimRecord:
        """Move a claim through the review lifecycle (ontology §5.2)."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            claim = self._claim(uow, workspace_id, claim_id)
            self._require_current(claim)
            claim = self._transition(uow, principal, claim, to_status, reason)
            return self._record(uow, claim)

    def correct(
        self, principal: Principal, workspace_id: UUID, claim_id: UUID, command: CorrectClaim
    ) -> ClaimRecord:
        """Replace a claim with a corrected version (decision OQ-4).

        The original is kept and points at its successor. The successor starts as proposed and
        its evidence links start unverified, because they were confirmed for different wording.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            original = self._claim(uow, workspace_id, claim_id)
            self._require_current(original)
            now = self._clock()
            successor = Claim.create_by_human(
                tenant_id=original.tenant_id,
                workspace_id=original.workspace_id,
                claim_type=command.claim_type or original.claim_type,
                proposition=command.proposition,
                epistemic_status=command.epistemic_status or original.epistemic_status,
                paper_version_id=original.paper_version_id,
                project_id=original.project_id,
                qualifiers=(
                    command.qualifiers if command.qualifiers is not None else original.qualifiers
                ),
                created_at=now,
                created_by=principal.user_id,
            )
            uow.claims.add_claim(successor)
            carried = [
                EvidenceInput(link.evidence_span_id, link.evidence_role)
                for link in uow.claims.list_evidence(original.id)
            ]
            links = self._link(uow, principal, successor, carried)
            uow.claims.add_snapshot(
                successor,
                "created_as_correction",
                claim_snapshot(successor, links),
                principal.user_id,
            )

            superseded = uow.claims.mark_superseded(original, successor.id)
            if superseded is None:
                raise ConflictError(_STALE)
            uow.claims.add_snapshot(
                superseded,
                "superseded",
                claim_snapshot(superseded, uow.claims.list_evidence(original.id)),
                principal.user_id,
            )
            uow.activity.record(
                actor=principal,
                action="claim.superseded",
                object_type="claim",
                object_id=original.id,
                workspace_id=workspace_id,
                project_id=original.project_id,
                before={"proposition": original.proposition},
                after={
                    "superseded_by_id": str(successor.id),
                    "proposition": successor.proposition,
                    "reason": command.reason,
                },
            )
            return ClaimRecord(successor, links)

    # --------------------------------------------------------------------- helpers
    @staticmethod
    def _claim(uow: UnitOfWork, workspace_id: UUID, claim_id: UUID) -> Claim:
        claim = uow.claims.get_claim(workspace_id, claim_id)
        if claim is None:
            raise NotFoundError("claim", claim_id)
        return claim

    @staticmethod
    def _require_current(claim: Claim) -> None:
        if claim.superseded_by_id is not None:
            raise ConflictError(
                f"this claim was replaced by {claim.superseded_by_id}; work on that one instead"
            )

    @staticmethod
    def _record(uow: UnitOfWork, claim: Claim) -> ClaimRecord:
        return ClaimRecord(
            claim, uow.claims.list_evidence(claim.id), uow.claims.list_reviews(claim.id)
        )

    @staticmethod
    def _links_with_versions(uow: UnitOfWork, claim: Claim) -> list[tuple[ClaimEvidence, UUID]]:
        links = uow.claims.list_evidence(claim.id)
        spans = uow.library.get_spans(claim.workspace_id, {link.evidence_span_id for link in links})
        return [
            (link, spans[link.evidence_span_id].paper_version_id)
            for link in links
            if link.evidence_span_id in spans
        ]

    def _link(
        self,
        uow: UnitOfWork,
        principal: Principal,
        claim: Claim,
        evidence: Sequence[EvidenceInput],
    ) -> list[ClaimEvidence]:
        requested = list(dict.fromkeys(evidence))
        spans = uow.library.get_spans(
            claim.workspace_id, {item.evidence_span_id for item in requested}
        )
        links: list[ClaimEvidence] = []
        for item in requested:
            if item.evidence_span_id not in spans:
                raise NotFoundError("evidence span", item.evidence_span_id)
            link = ClaimEvidence.create(
                claim=claim,
                evidence_span_id=item.evidence_span_id,
                evidence_role=item.evidence_role,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.claims.add_evidence(link)
            links.append(link)
        return links

    def _transition(
        self,
        uow: UnitOfWork,
        principal: Principal,
        claim: Claim,
        to_status: ReviewStatus,
        reason: str | None,
    ) -> Claim:
        current = claim.review_status
        if not can_transition(current, to_status, ActorKind.USER):
            raise InvalidTransitionError(
                f"a reviewer cannot move a claim from {current.value} to {to_status.value}"
            )
        note = reason.strip() if reason else None
        if to_status in _REASON_REQUIRED and not note:
            raise InvalidInputError(f"a reason is required to mark a claim {to_status.value}")
        if to_status.is_accepted:
            require_acceptable(claim, self._links_with_versions(uow, claim))

        updated = uow.claims.update_review_status(claim, to_status)
        if updated is None:
            raise ConflictError(_STALE)
        uow.claims.add_review(
            ClaimReview(
                id=new_id(),
                tenant_id=claim.tenant_id,
                workspace_id=claim.workspace_id,
                claim_id=claim.id,
                reviewer_id=principal.user_id,
                from_status=current,
                to_status=to_status,
                reason=note,
                actor=ActorKind.USER,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
        )
        uow.claims.add_snapshot(
            updated,
            f"review:{to_status.value}",
            claim_snapshot(updated, uow.claims.list_evidence(claim.id)),
            principal.user_id,
        )
        uow.activity.record(
            actor=principal,
            action="claim.review_status_changed",
            object_type="claim",
            object_id=claim.id,
            workspace_id=claim.workspace_id,
            project_id=claim.project_id,
            before={"review_status": current.value},
            after={"review_status": to_status.value, "reason": note},
        )
        return updated
