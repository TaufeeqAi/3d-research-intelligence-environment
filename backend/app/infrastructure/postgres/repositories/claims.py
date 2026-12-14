from collections.abc import Collection, Mapping
from typing import Any
from uuid import UUID

from sqlalchemy import Connection, and_, func, insert, or_, select, update

from app.domain.claims.models import Claim, ClaimEvidence, ClaimReview
from app.domain.common.ids import new_id
from app.domain.vocabulary import ReviewStatus
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.extraction import (
    claim_evidence,
    claim_reviews,
    claim_versions,
    claims,
)


class PostgresClaimRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ---------------------------------------------------------------------- claims
    def add_claim(self, claim: Claim) -> None:
        self._connection.execute(insert(claims).values(to_values(claim, claims)))

    def get_claim(self, workspace_id: UUID, claim_id: UUID) -> Claim | None:
        row = self._connection.execute(
            select(claims).where(claims.c.workspace_id == workspace_id, claims.c.id == claim_id)
        ).one_or_none()
        return to_model(Claim, row) if row else None

    def list_claims(
        self,
        workspace_id: UUID,
        *,
        paper_version_id: UUID | None,
        project_id: UUID | None,
        review_status: ReviewStatus | None,
        limit: int,
        offset: int,
    ) -> list[Claim]:
        statement = select(claims).where(claims.c.workspace_id == workspace_id)
        if paper_version_id is not None:
            statement = statement.where(claims.c.paper_version_id == paper_version_id)
        # Claims asserted inside a project are visible only when that project is asked for.
        if project_id is not None:
            statement = statement.where(claims.c.project_id == project_id)
        else:
            statement = statement.where(claims.c.project_id.is_(None))
        if review_status is not None:
            statement = statement.where(claims.c.review_status == review_status.value)
        rows = self._connection.execute(
            statement.order_by(claims.c.id.desc()).limit(limit).offset(offset)
        )
        return [to_model(Claim, row) for row in rows]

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
        in_scope = claims.c.project_id == project_id
        if paper_version_ids:
            in_scope = or_(
                in_scope,
                and_(
                    claims.c.project_id.is_(None),
                    claims.c.paper_version_id.in_(list(paper_version_ids)),
                ),
            )
        statement = select(claims).where(
            claims.c.workspace_id == workspace_id,
            in_scope,
            claims.c.superseded_by_id.is_(None),
            claims.c.review_status != ReviewStatus.REJECTED.value,
        )
        if claim_ids is not None:
            if not claim_ids:
                return []
            statement = statement.where(claims.c.id.in_(list(claim_ids)))
        if review_status is not None:
            statement = statement.where(claims.c.review_status == review_status.value)
        statement = statement.order_by(claims.c.id).offset(offset)
        if limit is not None:
            statement = statement.limit(limit)
        rows = self._connection.execute(statement)
        return [to_model(Claim, row) for row in rows]

    def update_review_status(self, claim: Claim, status: ReviewStatus) -> Claim | None:
        return self._update_if_unchanged(claim, review_status=status.value)

    def mark_superseded(self, claim: Claim, successor_id: UUID) -> Claim | None:
        return self._update_if_unchanged(claim, superseded_by_id=successor_id)

    def _update_if_unchanged(self, claim: Claim, **changes: Any) -> Claim | None:
        row = self._connection.execute(
            update(claims)
            .where(claims.c.id == claim.id, claims.c.row_version == claim.row_version)
            .values(**changes)
            .returning(claims)
        ).one_or_none()
        return to_model(Claim, row) if row else None

    # -------------------------------------------------------------------- evidence
    def add_evidence(self, link: ClaimEvidence) -> None:
        self._connection.execute(insert(claim_evidence).values(to_values(link, claim_evidence)))

    def get_evidence(self, claim_id: UUID, link_id: UUID) -> ClaimEvidence | None:
        row = self._connection.execute(
            select(claim_evidence).where(
                claim_evidence.c.claim_id == claim_id, claim_evidence.c.id == link_id
            )
        ).one_or_none()
        return to_model(ClaimEvidence, row) if row else None

    def list_evidence(self, claim_id: UUID) -> list[ClaimEvidence]:
        rows = self._connection.execute(
            select(claim_evidence)
            .where(claim_evidence.c.claim_id == claim_id)
            .order_by(claim_evidence.c.id)
        )
        return [to_model(ClaimEvidence, row) for row in rows]

    def evidence_of_claims(self, claim_ids: Collection[UUID]) -> list[ClaimEvidence]:
        if not claim_ids:
            return []
        rows = self._connection.execute(
            select(claim_evidence)
            .where(claim_evidence.c.claim_id.in_(list(claim_ids)))
            .order_by(claim_evidence.c.claim_id, claim_evidence.c.id)
        )
        return [to_model(ClaimEvidence, row) for row in rows]

    def save_verification(self, link: ClaimEvidence) -> bool:
        result = self._connection.execute(
            update(claim_evidence)
            .where(claim_evidence.c.id == link.id, claim_evidence.c.row_version == link.row_version)
            .values(
                verification_status=link.verification_status.value,
                verification_details=dict(link.verification_details),
                verifier_kind=link.verifier_kind.value if link.verifier_kind else None,
                verifier_id=link.verifier_id,
                verifier_version=link.verifier_version,
                checked_at=link.checked_at,
            )
        )
        return result.rowcount == 1

    # --------------------------------------------------------------------- history
    def add_review(self, review: ClaimReview) -> None:
        self._connection.execute(insert(claim_reviews).values(to_values(review, claim_reviews)))

    def list_reviews(self, claim_id: UUID) -> list[ClaimReview]:
        rows = self._connection.execute(
            select(claim_reviews)
            .where(claim_reviews.c.claim_id == claim_id)
            .order_by(claim_reviews.c.id)
        )
        return [to_model(ClaimReview, row) for row in rows]

    def add_snapshot(
        self, claim: Claim, change_kind: str, snapshot: Mapping[str, Any], created_by: UUID | None
    ) -> int:
        latest = self._connection.execute(
            select(func.coalesce(func.max(claim_versions.c.version_number), 0)).where(
                claim_versions.c.claim_id == claim.id
            )
        ).scalar_one()
        version_number = int(latest) + 1
        self._connection.execute(
            insert(claim_versions).values(
                id=new_id(),
                tenant_id=claim.tenant_id,
                workspace_id=claim.workspace_id,
                claim_id=claim.id,
                version_number=version_number,
                review_status=claim.review_status.value,
                change_kind=change_kind,
                snapshot=dict(snapshot),
                created_by=created_by,
            )
        )
        return version_number
