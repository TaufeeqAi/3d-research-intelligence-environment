"""Conflict assessments between claims or results of a project (workflow D).

Code proposes; a person decides. Discovery and opening write *candidate* assessments with the
conditions that match, differ or are unknown, the evidence of each side, the alternative
explanations to rule out and a proposed type (requirements D1 to D3). A reviewer starts a
review, then assesses or dismisses with a reason (D4). A decided assessment is final: revising
it writes a new assessment that replaces it, so the history of a pair is kept as a line of
assessments, never overwritten. The database enforces the same lifecycle (migration 0007).
"""

import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.analysis.common import (
    MAX_TEXT,
    STALE,
    check_version,
    optional_text,
    required_text,
)
from app.application.analysis.sides import (
    ProjectScope,
    claim_sides,
    load_side,
    project_scope,
    result_sides,
)
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.analysis.conflicts import (
    CONFLICT_RULES_VERSION,
    MAX_CANDIDATES,
    ConflictAnalysis,
    Side,
    analyse,
    condition_evidence,
    detect,
    evidence_of,
)
from app.domain.analysis.models import ConflictAssessment, ConflictEvidence, SideRef, pair_key
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    InvalidTransitionError,
    NotFoundError,
)
from app.domain.common.ids import new_id
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.models import EvidenceSpan
from app.domain.vocabulary import ConflictOrigin, ConflictStatus, ConflictType, EvidenceRole


@dataclass(frozen=True, slots=True)
class ConflictSettings:
    # New candidates written by one discovery run at most.
    max_candidates: int = MAX_CANDIDATES


@dataclass(frozen=True, slots=True)
class EvidenceView:
    link: ConflictEvidence
    span: EvidenceSpan | None
    paper_id: UUID | None = None
    paper_title: str | None = None
    version_label: str | None = None


@dataclass(frozen=True, slots=True)
class ConflictView:
    assessment: ConflictAssessment
    evidence: list[EvidenceView] = field(default_factory=list)
    # Assessments of the same pair, this one included.
    revisions: int = 1


@dataclass(frozen=True, slots=True)
class Discovery:
    created: list[ConflictAssessment]
    pairs_found: int
    already_assessed: int
    truncated: bool
    results_considered: int
    claims_considered: int
    rules: str = CONFLICT_RULES_VERSION


def _links(
    assessment: ConflictAssessment,
    a: Side,
    b: Side,
    analysis: ConflictAnalysis,
    principal: Principal,
    skip: set[tuple[UUID, str]] | None = None,
) -> list[ConflictEvidence]:
    """The evidence of each side's own statement, and of the conditions compared."""
    rows = [*analysis.matching, *analysis.differing, *analysis.unknown]
    taken = set(skip or ())
    links: list[ConflictEvidence] = []
    for letter, side in (("a", a), ("b", b)):
        own = list(evidence_of(side))
        conditions = sorted(condition_evidence(side, rows, letter) - set(own), key=str)
        for span_id, role in [
            *((s, EvidenceRole.SUPPORT) for s in own),
            *((s, EvidenceRole.CONTEXT) for s in conditions),
        ]:
            if (span_id, letter) in taken:
                continue
            taken.add((span_id, letter))
            links.append(
                ConflictEvidence(
                    id=new_id(),
                    tenant_id=assessment.tenant_id,
                    workspace_id=assessment.workspace_id,
                    project_id=assessment.project_id,
                    conflict_assessment_id=assessment.id,
                    evidence_span_id=span_id,
                    side=letter,
                    evidence_role=role,
                    created_at=assessment.created_at,
                    created_by=principal.user_id,
                )
            )
    return links


class ConflictService:
    def __init__(
        self,
        uow: UnitOfWorkFactory,
        *,
        settings: ConflictSettings | None = None,
        clock: Clock = utc_now,
    ) -> None:
        self._uow = uow
        self._settings = settings or ConflictSettings()
        self._clock = clock

    # ------------------------------------------------------------------------- reads
    def get(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, assessment_id: UUID
    ) -> ConflictView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            return self._view(uow, workspace_id, self._load(uow, project_id, assessment_id))

    def list_assessments(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        *,
        status: ConflictStatus | None = None,
        conflict_type: ConflictType | None = None,
        origin: ConflictOrigin | None = None,
        side_id: UUID | None = None,
        limit: int = 50,
        offset: int = 0,
    ) -> list[ConflictAssessment]:
        """Current assessments, newest first."""
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            return uow.analysis.list_conflicts(
                project_id,
                status=status,
                conflict_type=conflict_type,
                origin=origin,
                side_id=side_id,
                limit=limit,
                offset=offset,
            )

    def history(
        self, principal: Principal, workspace_id: UUID, project_id: UUID, assessment_id: UUID
    ) -> list[ConflictAssessment]:
        """Every assessment of the pair, oldest first (requirement D4)."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            project_scope(uow, workspace_id, project_id)
            self._load(uow, project_id, assessment_id)
            return uow.analysis.conflict_history(project_id, assessment_id)

    # ----------------------------------------------------------------------- opening
    def discover(self, principal: Principal, workspace_id: UUID, project_id: UUID) -> Discovery:
        """Write a candidate for every pair the rules find that has no current assessment.

        Pairs already assessed, decided or not, are left alone, so running discovery again
        adds only what changed. At most ``max_candidates`` are written per run.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            uow.analysis.lock_conflicts(project_id)
            results = result_sides(uow, workspace_id, scope)
            claims = claim_sides(uow, workspace_id, project_id, scope)
            detection = detect(results, claims, limit=sys.maxsize)
            existing = uow.analysis.current_pair_keys(project_id)
            fresh = [(a, b) for a, b in detection.pairs if pair_key(a.ref, b.ref) not in existing]
            limit = self._settings.max_candidates
            now = self._clock()
            created: list[ConflictAssessment] = []
            for a, b in fresh[:limit]:
                assessment, links = self._candidate(
                    principal, workspace_id, project_id, a, b, ConflictOrigin.SYSTEM_DETECTED
                )
                uow.analysis.add_conflict(assessment)
                uow.analysis.add_conflict_evidence(links)
                created.append(assessment)
            discovery = Discovery(
                created=created,
                pairs_found=len(detection.pairs),
                already_assessed=len(detection.pairs) - len(fresh),
                truncated=len(fresh) > limit,
                results_considered=len(results),
                claims_considered=len(claims),
            )
            uow.activity.record(
                actor=principal,
                action="conflict_assessments.discovered",
                object_type="project",
                object_id=project_id,
                workspace_id=workspace_id,
                project_id=project_id,
                after={
                    "rules": CONFLICT_RULES_VERSION,
                    "pairs_found": discovery.pairs_found,
                    "created": len(created),
                    "already_assessed": discovery.already_assessed,
                    "truncated": discovery.truncated,
                    "at": now.isoformat(),
                },
            )
            return discovery

    def open(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        side_a: SideRef,
        side_b: SideRef,
    ) -> tuple[ConflictView, bool]:
        """Open an assessment of two claims or results (requirement D1). A pair that already
        has a current assessment returns it; the flag says whether one was created."""
        if side_a == side_b:
            raise InvalidInputError("a conflict is assessed between two different items")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            a = load_side(uow, workspace_id, project_id, scope, side_a)
            b = load_side(uow, workspace_id, project_id, scope, side_b)
            uow.analysis.lock_conflicts(project_id)
            existing = uow.analysis.current_conflict(project_id, pair_key(side_a, side_b))
            if existing is not None:
                return self._view(uow, workspace_id, existing), False
            assessment, links = self._candidate(
                principal, workspace_id, project_id, a, b, ConflictOrigin.HUMAN
            )
            uow.analysis.add_conflict(assessment)
            uow.analysis.add_conflict_evidence(links)
            self._audit(uow, principal, "conflict_assessment.opened", assessment)
            return self._view(uow, workspace_id, assessment), True

    def refresh(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> ConflictView:
        """Analyse an open assessment again from the records as they are now."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            assessment = self._load(uow, project_id, assessment_id)
            check_version(assessment.row_version, expected_version)
            if assessment.status.is_final or not assessment.is_current:
                raise InvalidTransitionError(
                    "a decided assessment is final; revise it to assess the pair again"
                )
            a, b = self._sides(uow, workspace_id, project_id, scope, assessment)
            analysis = analyse(a, b)
            updated = uow.analysis.update_conflict(assessment.analysed(analysis.as_record()))
            if updated is None:
                raise ConflictError(STALE)
            known = {
                (link.evidence_span_id, link.side)
                for link in uow.analysis.list_conflict_evidence(assessment.id)
            }
            uow.analysis.add_conflict_evidence(
                _links(updated, a, b, analysis, principal, skip=known)
            )
            self._audit(uow, principal, "conflict_assessment.refreshed", updated)
            return self._view(uow, workspace_id, updated)

    def revise(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> ConflictView:
        """Assess a decided pair again: a new candidate replaces the decided assessment,
        which stays in the history unchanged."""
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.WRITE_CLAIMS)
            scope = project_scope(uow, workspace_id, project_id)
            uow.analysis.lock_conflicts(project_id)
            previous = self._load(uow, project_id, assessment_id)
            check_version(previous.row_version, expected_version)
            if not previous.is_current:
                raise InvalidTransitionError("this assessment was already revised")
            if not previous.status.is_final:
                raise InvalidTransitionError(
                    "an open assessment is refreshed, not revised; only a decided one is revised"
                )
            a, b = self._sides(uow, workspace_id, project_id, scope, previous)
            if not uow.analysis.replace_conflict(previous):
                raise ConflictError(STALE)
            successor, links = self._candidate(
                principal,
                workspace_id,
                project_id,
                a,
                b,
                ConflictOrigin.HUMAN,
                side_a=previous.side_a,
                side_b=previous.side_b,
                supersedes_id=previous.id,
            )
            uow.analysis.add_conflict(successor)
            uow.analysis.add_conflict_evidence(links)
            self._audit(
                uow,
                principal,
                "conflict_assessment.revised",
                successor,
                before={"assessment_id": str(previous.id), "status": previous.status.value},
            )
            return self._view(uow, workspace_id, successor)

    # ------------------------------------------------------------------------ review
    def start_review(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        *,
        expected_version: int | None = None,
    ) -> ConflictView:
        return self._decide(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version,
            allowed=(ConflictStatus.CANDIDATE,),
            action="conflict_assessment.review_started",
            change=lambda a: replace(a, status=ConflictStatus.UNDER_REVIEW),
        )

    def assess(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        *,
        conflict_type: ConflictType,
        decision: str,
        rationale: str | None = None,
        expected_version: int | None = None,
    ) -> ConflictView:
        """Record the reviewer's decision: the conflict type and the conclusion (D4)."""
        conclusion = required_text(decision, "decision", limit=MAX_TEXT)
        reason = optional_text(rationale, "rationale", limit=MAX_TEXT)
        now = self._clock()
        return self._decide(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version,
            allowed=(ConflictStatus.UNDER_REVIEW,),
            action="conflict_assessment.assessed",
            change=lambda a: replace(
                a,
                status=ConflictStatus.ASSESSED,
                conflict_type=conflict_type,
                decision=conclusion,
                decision_rationale=reason,
                decided_by=principal.user_id,
                decided_at=now,
            ),
        )

    def dismiss(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        *,
        rationale: str,
        expected_version: int | None = None,
    ) -> ConflictView:
        """Set a candidate aside as not worth assessing, with the reason."""
        reason = required_text(rationale, "rationale", limit=MAX_TEXT)
        now = self._clock()
        return self._decide(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version,
            allowed=(ConflictStatus.CANDIDATE, ConflictStatus.UNDER_REVIEW),
            action="conflict_assessment.dismissed",
            change=lambda a: replace(
                a,
                status=ConflictStatus.DISMISSED,
                decision_rationale=reason,
                decided_by=principal.user_id,
                decided_at=now,
            ),
        )

    # ----------------------------------------------------------------------- helpers
    def _decide(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        assessment_id: UUID,
        expected_version: int | None,
        *,
        allowed: Sequence[ConflictStatus],
        action: str,
        change: Callable[[ConflictAssessment], ConflictAssessment],
    ) -> ConflictView:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.REVIEW)
            project_scope(uow, workspace_id, project_id)
            assessment = self._load(uow, project_id, assessment_id)
            check_version(assessment.row_version, expected_version)
            if assessment.status not in allowed or not assessment.is_current:
                raise InvalidTransitionError(
                    f"an assessment that is {assessment.status.value}"
                    f"{'' if assessment.is_current else ' and replaced'} cannot be changed so"
                )
            updated = uow.analysis.update_conflict(change(assessment))
            if updated is None:
                raise ConflictError(STALE)
            self._audit(
                uow,
                principal,
                action,
                updated,
                before={"status": assessment.status.value},
            )
            return self._view(uow, workspace_id, updated)

    def _candidate(
        self,
        principal: Principal,
        workspace_id: UUID,
        project_id: UUID,
        a: Side,
        b: Side,
        origin: ConflictOrigin,
        *,
        side_a: SideRef | None = None,
        side_b: SideRef | None = None,
        supersedes_id: UUID | None = None,
    ) -> tuple[ConflictAssessment, list[ConflictEvidence]]:
        analysis = analyse(a, b)
        assessment = ConflictAssessment.open(
            tenant_id=principal.tenant_id,
            workspace_id=workspace_id,
            project_id=project_id,
            side_a=side_a or a.ref,
            side_b=side_b or b.ref,
            origin=origin,
            created_at=self._clock(),
            created_by=principal.user_id,
            supersedes_id=supersedes_id,
        ).analysed(analysis.as_record())
        return assessment, _links(assessment, a, b, analysis, principal)

    @staticmethod
    def _sides(
        uow: UnitOfWork,
        workspace_id: UUID,
        project_id: UUID,
        scope: ProjectScope,
        assessment: ConflictAssessment,
    ) -> tuple[Side, Side]:
        sides: list[Side] = []
        for letter, ref in (("a", assessment.side_a), ("b", assessment.side_b)):
            try:
                sides.append(load_side(uow, workspace_id, project_id, scope, ref))
            except NotFoundError as error:
                raise InvalidInputError(
                    f"side {letter} is no longer a current {ref.side_type.value} of this "
                    "project (it was rejected, superseded or its paper left the project); "
                    "open an assessment of the current one instead"
                ) from error
        return sides[0], sides[1]

    @staticmethod
    def _load(uow: UnitOfWork, project_id: UUID, assessment_id: UUID) -> ConflictAssessment:
        assessment = uow.analysis.get_conflict(project_id, assessment_id)
        if assessment is None:
            raise NotFoundError("conflict assessment", assessment_id)
        return assessment

    @staticmethod
    def _view(uow: UnitOfWork, workspace_id: UUID, assessment: ConflictAssessment) -> ConflictView:
        links = uow.analysis.list_conflict_evidence(assessment.id)
        spans = uow.library.get_spans(workspace_id, {link.evidence_span_id for link in links})
        labels = uow.retrieval.version_labels({span.paper_version_id for span in spans.values()})
        titles = uow.library.paper_titles(workspace_id, {paper for paper, _ in labels.values()})
        evidence: list[EvidenceView] = []
        for link in links:
            span = spans.get(link.evidence_span_id)
            label = labels.get(span.paper_version_id) if span else None
            evidence.append(
                EvidenceView(
                    link,
                    span,
                    paper_id=label[0] if label else None,
                    paper_title=titles.get(label[0]) if label else None,
                    version_label=label[1] if label else None,
                )
            )
        history = uow.analysis.conflict_history(assessment.project_id, assessment.id)
        return ConflictView(assessment, evidence, revisions=max(1, len(history)))

    @staticmethod
    def _audit(
        uow: UnitOfWork,
        principal: Principal,
        action: str,
        assessment: ConflictAssessment,
        *,
        before: dict[str, str] | None = None,
    ) -> None:
        uow.activity.record(
            actor=principal,
            action=action,
            object_type="conflict_assessment",
            object_id=assessment.id,
            workspace_id=assessment.workspace_id,
            project_id=assessment.project_id,
            before=before,
            after={
                "status": assessment.status.value,
                "proposed_type": assessment.proposed_type.value
                if assessment.proposed_type
                else None,
                "conflict_type": assessment.conflict_type.value
                if assessment.conflict_type
                else None,
                "sides": [assessment.side_a.key, assessment.side_b.key],
            },
        )
