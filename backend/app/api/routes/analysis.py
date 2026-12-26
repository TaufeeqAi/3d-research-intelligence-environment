"""Conflict assessments, gap analyses and hypotheses of a project (workflows D and E)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query, Response, status

from app.api import schemas
from app.api.dependencies import ConflictsDep, GapsDep, HypothesesDep, PrincipalDep
from app.api.errors import ERROR_RESPONSES, SEARCH_ERROR_RESPONSES
from app.api.guard import GuardedRoute
from app.api.json_limits import MAX_OFFSET
from app.application.analysis.conflicts import ConflictView, Discovery
from app.application.analysis.hypotheses import (
    BaselineInput,
    HypothesisInput,
    HypothesisView,
    ProposalInput,
)
from app.domain.analysis.hypotheses import REVIEW_REQUIREMENTS, PlannedCondition
from app.domain.analysis.models import ConflictAssessment, Hypothesis, SideRef
from app.domain.retrieval.records import RunRecord
from app.domain.vocabulary import ConflictOrigin, ConflictStatus, ConflictType, HypothesisStatus

router = APIRouter(
    route_class=GuardedRoute, prefix="/workspaces/{workspace_id}/projects/{project_id}"
)

Limit = Annotated[int, Query(ge=1, le=200)]
# The hypothesis version a removal was made from; a newer one refuses it (409).
ExpectedVersion = Annotated[int | None, Query(ge=1, le=2**31 - 1)]
Offset = Annotated[int, Query(ge=0, le=MAX_OFFSET)]


# --------------------------------------------------------------------------- converters
def _side(ref: SideRef) -> schemas.ConflictSide:
    return schemas.ConflictSide(type=ref.side_type, id=ref.side_id)


def _assessment(a: ConflictAssessment) -> schemas.ConflictAssessment:
    return schemas.ConflictAssessment(
        id=a.id,
        project_id=a.project_id,
        side_a=_side(a.side_a),
        side_b=_side(a.side_b),
        origin=a.origin,
        proposed_type=a.proposed_type,
        conflict_type=a.conflict_type,
        matching_conditions=[schemas.ConditionRow.model_validate(r) for r in a.matching_conditions],
        differing_conditions=[
            schemas.ConditionRow.model_validate(r) for r in a.differing_conditions
        ],
        unknown_conditions=[schemas.ConditionRow.model_validate(r) for r in a.unknown_conditions],
        alternative_explanations=[
            schemas.AlternativeExplanation.model_validate(e) for e in a.alternative_explanations
        ],
        analysis=dict(a.analysis),
        status=a.status,
        decision=a.decision,
        decision_rationale=a.decision_rationale,
        decided_by=a.decided_by,
        decided_at=a.decided_at,
        supersedes_id=a.supersedes_id,
        is_current=a.is_current,
        created_at=a.created_at,
        created_by=a.created_by,
        updated_at=a.updated_at,
        row_version=a.row_version,
    )


def _detail(view: ConflictView) -> schemas.ConflictAssessmentDetail:
    base = _assessment(view.assessment)
    return schemas.ConflictAssessmentDetail(
        **base.model_dump(),
        evidence=[
            schemas.ConflictEvidence(
                id=item.link.id,
                side=item.link.side,
                evidence_role=item.link.evidence_role,
                span_id=item.link.evidence_span_id,
                paper_id=item.paper_id,
                paper_title=item.paper_title,
                version_label=item.version_label,
                page_start=item.span.page_start if item.span else None,
                page_end=item.span.page_end if item.span else None,
                exact_text=item.span.exact_text if item.span else None,
            )
            for item in view.evidence
        ],
        revisions=view.revisions,
    )


def _discovery(found: Discovery) -> schemas.ConflictDiscovery:
    return schemas.ConflictDiscovery(
        rules=found.rules,
        results_considered=found.results_considered,
        claims_considered=found.claims_considered,
        pairs_found=found.pairs_found,
        already_assessed=found.already_assessed,
        truncated=found.truncated,
        created=[_assessment(a) for a in found.created],
    )


def _gap_analysis(run: RunRecord) -> schemas.GapAnalysis:
    return schemas.GapAnalysis(
        id=run.id,
        project_id=run.project_id,
        status=run.status,
        created_at=run.created_at,
        finished_at=run.finished_at,
        outputs=schemas.GapAnalysisOutputs.model_validate(run.outputs) if run.outputs else None,
        error=schemas.RunFailure.model_validate(run.error) if run.error else None,
        versions=dict(run.versions),
    )


def _hypothesis(h: Hypothesis) -> schemas.Hypothesis:
    return schemas.Hypothesis(
        id=h.id,
        project_id=h.project_id,
        origin=h.origin,
        generating_run_id=h.generating_run_id,
        statement=h.statement,
        motivation=h.motivation,
        null_hypothesis=h.null_hypothesis,
        null_not_applicable_reason=h.null_not_applicable_reason,
        assumptions=list(h.assumptions),
        predicted_observation=h.predicted_observation,
        coverage_record_id=h.coverage_record_id,
        counterevidence_searched_at=h.counterevidence_searched_at,
        feasibility=dict(h.feasibility),
        basis=dict(h.basis),
        status=h.status,
        created_at=h.created_at,
        created_by=h.created_by,
        updated_at=h.updated_at,
        row_version=h.row_version,
    )


def _hypothesis_detail(view: HypothesisView) -> schemas.HypothesisDetail:
    base = _hypothesis(view.hypothesis)
    return schemas.HypothesisDetail(
        **base.model_dump(),
        evidence=[
            schemas.HypothesisEvidence(
                id=item.link.id,
                evidence_role=item.link.evidence_role,
                evidence_span_id=item.link.evidence_span_id,
                claim_id=item.link.claim_id,
                result_id=item.link.result_id,
                note=item.link.note,
                label=item.label,
                paper_title=item.paper_title,
                version_label=item.version_label,
                page_start=item.span.page_start if item.span else None,
                page_end=item.span.page_end if item.span else None,
                created_at=item.link.created_at,
            )
            for item in view.evidence
        ],
        criteria=[schemas.FalsificationCriterion.model_validate(c) for c in view.criteria],
        proposals=[
            schemas.ExperimentProposal(
                id=p.proposal.id,
                design_summary=p.proposal.design_summary,
                datasets=[dict(d) for d in p.proposal.datasets],
                metrics=[dict(m) for m in p.proposal.metrics],
                controls=list(p.proposal.controls),
                seeds=list(p.proposal.seeds),
                compute_estimate=dict(p.proposal.compute_estimate),
                status=p.proposal.status,
                planned_conditions=[
                    schemas.PlannedCondition.model_validate(c) for c in p.planned_conditions
                ],
                baselines=[
                    schemas.ExperimentBaseline(
                        id=b.baseline.id,
                        baseline_entity_id=b.baseline.baseline_entity_id,
                        entity_name=b.entity_name,
                        reported_result_id=b.baseline.reported_result_id,
                        result_label=b.result_label,
                        comparability=b.baseline.comparability,
                        comparison=schemas.Comparability.model_validate(b.comparison.as_json())
                        if b.comparison
                        else None,
                        notes=b.baseline.notes,
                    )
                    for b in p.baselines
                ],
                created_at=p.proposal.created_at,
            )
            for p in view.proposals
        ],
        coverage=schemas.CoverageRecord.model_validate(view.coverage) if view.coverage else None,
        reviews=[schemas.HumanReview.model_validate(r) for r in view.reviews],
        missing_for_review=[
            schemas.ReviewRequirement(key=key, description=REVIEW_REQUIREMENTS[key])
            for key in view.missing
        ],
    )


# -------------------------------------------------------------------- conflict assessments
@router.post(
    "/conflicts/discover",
    operation_id="discoverConflicts",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def discover_conflicts(
    workspace_id: UUID, project_id: UUID, principal: PrincipalDep, conflicts: ConflictsDep
) -> schemas.ConflictDiscovery:
    """Write a candidate assessment for every pair of results or claims the rules find that
    has no current assessment. Running it again adds only new pairs."""
    return _discovery(conflicts.discover(principal, workspace_id, project_id))


@router.post(
    "/conflicts",
    operation_id="openConflictAssessment",
    tags=["conflicts"],
    status_code=status.HTTP_201_CREATED,
    responses={**ERROR_RESPONSES, 200: {"description": "The pair already has an assessment."}},
)
def open_conflict_assessment(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.ConflictOpenRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
    response: Response,
) -> schemas.ConflictAssessmentDetail:
    """Open an assessment of two claims or results (requirement D1), with the matching,
    differing and unknown conditions, the evidence of each side, the alternative explanations
    and a proposed type. A pair that already has a current assessment returns it (200)."""
    view, created = conflicts.open(
        principal,
        workspace_id,
        project_id,
        SideRef(body.side_a.type, body.side_a.id),
        SideRef(body.side_b.type, body.side_b.id),
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return _detail(view)


@router.get(
    "/conflicts",
    operation_id="listConflictAssessments",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def list_conflict_assessments(
    workspace_id: UUID,
    project_id: UUID,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
    status_filter: Annotated[ConflictStatus | None, Query(alias="status")] = None,
    conflict_type: ConflictType | None = None,
    origin: ConflictOrigin | None = None,
    side_id: UUID | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.ConflictAssessmentList:
    """Current assessments, newest first. ``conflict_type`` matches the decided type or,
    before a decision, the proposed one."""
    items = conflicts.list_assessments(
        principal,
        workspace_id,
        project_id,
        status=status_filter,
        conflict_type=conflict_type,
        origin=origin,
        side_id=side_id,
        limit=limit,
        offset=offset,
    )
    return schemas.ConflictAssessmentList(items=[_assessment(a) for a in items])


@router.get(
    "/conflicts/{assessment_id}",
    operation_id="getConflictAssessment",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def get_conflict_assessment(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    return _detail(conflicts.get(principal, workspace_id, project_id, assessment_id))


@router.get(
    "/conflicts/{assessment_id}/history",
    operation_id="listConflictHistory",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def list_conflict_history(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentList:
    """Every assessment of the same pair, oldest first, decided ones unchanged (D4)."""
    items = conflicts.history(principal, workspace_id, project_id, assessment_id)
    return schemas.ConflictAssessmentList(items=[_assessment(a) for a in items])


@router.post(
    "/conflicts/{assessment_id}/refresh",
    operation_id="refreshConflictAssessment",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def refresh_conflict_assessment(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    """Analyse an open assessment again from the records as they are now."""
    return _detail(
        conflicts.refresh(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/conflicts/{assessment_id}/revise",
    operation_id="reviseConflictAssessment",
    tags=["conflicts"],
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def revise_conflict_assessment(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    """Assess a decided pair again. The new candidate replaces the decided assessment, which
    stays unchanged in the history."""
    return _detail(
        conflicts.revise(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/conflicts/{assessment_id}/start-review",
    operation_id="startConflictReview",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def start_conflict_review(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    return _detail(
        conflicts.start_review(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/conflicts/{assessment_id}/assess",
    operation_id="assessConflict",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def assess_conflict(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    body: schemas.ConflictAssessRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    """Record the reviewer's decision: the conflict type and the conclusion (D4). The
    assessment is final afterwards; revise it to assess the pair again."""
    return _detail(
        conflicts.assess(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            conflict_type=body.conflict_type,
            decision=body.decision,
            rationale=body.rationale,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/conflicts/{assessment_id}/dismiss",
    operation_id="dismissConflict",
    tags=["conflicts"],
    responses=ERROR_RESPONSES,
)
def dismiss_conflict(
    workspace_id: UUID,
    project_id: UUID,
    assessment_id: UUID,
    body: schemas.ConflictDismissRequest,
    principal: PrincipalDep,
    conflicts: ConflictsDep,
) -> schemas.ConflictAssessmentDetail:
    return _detail(
        conflicts.dismiss(
            principal,
            workspace_id,
            project_id,
            assessment_id,
            rationale=body.rationale,
            expected_version=body.expected_version,
        )
    )


# --------------------------------------------------------------------------- gap analyses
@router.post(
    "/gap-analyses",
    operation_id="runGapAnalysis",
    tags=["gaps"],
    status_code=status.HTTP_201_CREATED,
    responses=SEARCH_ERROR_RESPONSES,
)
def run_gap_analysis(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.GapAnalysisRequest,
    principal: PrincipalDep,
    gaps: GapsDep,
) -> schemas.GapAnalysis:
    """Candidate gaps in the extracted results of the project's papers, each checked against
    their text, with what was searched and what that leaves out (requirement E2)."""
    return _gap_analysis(
        gaps.analyse(principal, workspace_id, project_id, metric_id=body.metric_id)
    )


@router.get(
    "/gap-analyses",
    operation_id="listGapAnalyses",
    tags=["gaps"],
    responses=ERROR_RESPONSES,
)
def list_gap_analyses(
    workspace_id: UUID,
    project_id: UUID,
    principal: PrincipalDep,
    gaps: GapsDep,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.GapAnalysisList:
    runs = gaps.list_runs(principal, workspace_id, project_id, limit, offset)
    return schemas.GapAnalysisList(items=[_gap_analysis(run) for run in runs])


@router.get(
    "/gap-analyses/{run_id}",
    operation_id="getGapAnalysis",
    tags=["gaps"],
    responses=ERROR_RESPONSES,
)
def get_gap_analysis(
    workspace_id: UUID, project_id: UUID, run_id: UUID, principal: PrincipalDep, gaps: GapsDep
) -> schemas.GapAnalysis:
    return _gap_analysis(gaps.get(principal, workspace_id, project_id, run_id))


# ----------------------------------------------------------------------------- hypotheses
@router.post(
    "/hypotheses/drafts/from-gap",
    operation_id="draftHypothesisFromGap",
    tags=["hypotheses"],
    status_code=status.HTTP_201_CREATED,
    responses=SEARCH_ERROR_RESPONSES,
)
def draft_hypothesis_from_gap(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.DraftFromGapRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """Draft a hypothesis from a candidate gap. The draft is proposed and waits for a person
    (requirement E4); its counter-evidence search runs as part of drafting."""
    return _hypothesis_detail(
        hypotheses.draft_from_gap(
            principal,
            workspace_id,
            project_id,
            gap_run_id=body.gap_run_id,
            candidate_index=body.candidate_index,
        )
    )


@router.post(
    "/hypotheses/drafts/from-conflict",
    operation_id="draftHypothesisFromConflict",
    tags=["hypotheses"],
    status_code=status.HTTP_201_CREATED,
    responses=SEARCH_ERROR_RESPONSES,
)
def draft_hypothesis_from_conflict(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.DraftFromConflictRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """Draft a hypothesis that one condition explains a conflict between two results."""
    return _hypothesis_detail(
        hypotheses.draft_from_conflict(
            principal, workspace_id, project_id, assessment_id=body.assessment_id
        )
    )


@router.post(
    "/hypotheses",
    operation_id="createHypothesis",
    tags=["hypotheses"],
    status_code=status.HTTP_201_CREATED,
    responses=ERROR_RESPONSES,
)
def create_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    body: schemas.HypothesisCreate,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.create(
            principal,
            workspace_id,
            project_id,
            HypothesisInput(
                statement=body.statement,
                motivation=body.motivation,
                null_hypothesis=body.null_hypothesis,
                null_not_applicable_reason=body.null_not_applicable_reason,
                assumptions=tuple(body.assumptions),
                predicted_observation=body.predicted_observation,
                feasibility=body.feasibility,
            ),
        )
    )


@router.get(
    "/hypotheses",
    operation_id="listHypotheses",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def list_hypotheses(
    workspace_id: UUID,
    project_id: UUID,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
    status_filter: Annotated[HypothesisStatus | None, Query(alias="status")] = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> schemas.HypothesisList:
    items = hypotheses.list_hypotheses(
        principal, workspace_id, project_id, status=status_filter, limit=limit, offset=offset
    )
    return schemas.HypothesisList(items=[_hypothesis(h) for h in items])


@router.get(
    "/hypotheses/{hypothesis_id}",
    operation_id="getHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def get_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(hypotheses.get(principal, workspace_id, project_id, hypothesis_id))


@router.patch(
    "/hypotheses/{hypothesis_id}",
    operation_id="updateHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def update_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.HypothesisUpdate,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """Change a draft or proposed hypothesis; only the fields given change."""
    changes = body.model_dump(exclude_unset=True, exclude={"expected_version"})
    return _hypothesis_detail(
        hypotheses.update(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            changes,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/evidence",
    operation_id="addHypothesisEvidence",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def add_hypothesis_evidence(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.HypothesisEvidenceRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.add_evidence(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            role=body.evidence_role,
            evidence_span_id=body.evidence_span_id,
            claim_id=body.claim_id,
            result_id=body.result_id,
            note=body.note,
            expected_version=body.expected_version,
        )
    )


@router.delete(
    "/hypotheses/{hypothesis_id}/evidence/{link_id}",
    operation_id="removeHypothesisEvidence",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def remove_hypothesis_evidence(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    link_id: UUID,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
    expected_version: ExpectedVersion = None,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.remove_evidence(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            link_id,
            expected_version=expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/criteria",
    operation_id="addFalsificationCriterion",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def add_falsification_criterion(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.CriterionRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.add_criterion(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            observable_outcome=body.observable_outcome,
            decision_rule=body.decision_rule,
            experiment_proposal_id=body.experiment_proposal_id,
            expected_version=body.expected_version,
        )
    )


@router.delete(
    "/hypotheses/{hypothesis_id}/criteria/{criterion_id}",
    operation_id="removeFalsificationCriterion",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def remove_falsification_criterion(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    criterion_id: UUID,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
    expected_version: ExpectedVersion = None,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.remove_criterion(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            criterion_id,
            expected_version=expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/proposals",
    operation_id="addExperimentProposal",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def add_experiment_proposal(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.ProposalRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """An experiment proposal: datasets, metrics with their protocols, planned conditions and
    baselines, each baseline with its comparability against the plan (requirement E3)."""
    return _hypothesis_detail(
        hypotheses.add_proposal(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            ProposalInput(
                design_summary=body.design_summary,
                datasets=tuple(d.model_dump(exclude={"protocol"}) for d in body.datasets),
                metrics=tuple(m.model_dump(exclude={"version"}) for m in body.metrics),
                controls=tuple(body.controls),
                seeds=tuple(body.seeds),
                compute_estimate=body.compute_estimate,
                planned_conditions=tuple(
                    PlannedCondition(c.key, c.value_text, c.unit) for c in body.planned_conditions
                ),
                baselines=tuple(
                    BaselineInput(b.entity_id, b.reported_result_id, b.notes)
                    for b in body.baselines
                ),
            ),
            expected_version=body.expected_version,
        )
    )


@router.delete(
    "/hypotheses/{hypothesis_id}/proposals/{proposal_id}",
    operation_id="removeExperimentProposal",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def remove_experiment_proposal(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    proposal_id: UUID,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
    expected_version: ExpectedVersion = None,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.remove_proposal(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            proposal_id,
            expected_version=expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/counterevidence-search",
    operation_id="searchHypothesisCounterevidence",
    tags=["hypotheses"],
    responses=SEARCH_ERROR_RESPONSES,
)
def search_hypothesis_counterevidence(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """Search the project's papers for evidence against the statement and the prediction.
    What was searched is recorded, and what was found is linked as evidence; when nothing is
    found the record says so for the searched scope only (rule C7, invariant I8)."""
    return _hypothesis_detail(
        hypotheses.search_counterevidence(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/propose",
    operation_id="proposeHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def propose_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.propose(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/submit",
    operation_id="submitHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def submit_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """Send a proposal to review. It needs a null hypothesis, a prediction, a falsification
    criterion, a coverage record and a counter-evidence search (requirement E1)."""
    return _hypothesis_detail(
        hypotheses.submit(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/review",
    operation_id="reviewHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def review_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.HypothesisReviewRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    """A reviewer's decision, kept as a human review: approved accepts the hypothesis,
    rejected rejects it, changes_requested sends it back to proposed (requirement E4)."""
    return _hypothesis_detail(
        hypotheses.review(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            decision=body.decision,
            rationale=body.rationale,
            expected_version=body.expected_version,
        )
    )


@router.post(
    "/hypotheses/{hypothesis_id}/archive",
    operation_id="archiveHypothesis",
    tags=["hypotheses"],
    responses=ERROR_RESPONSES,
)
def archive_hypothesis(
    workspace_id: UUID,
    project_id: UUID,
    hypothesis_id: UUID,
    body: schemas.VersionedRequest,
    principal: PrincipalDep,
    hypotheses: HypothesesDep,
) -> schemas.HypothesisDetail:
    return _hypothesis_detail(
        hypotheses.archive(
            principal,
            workspace_id,
            project_id,
            hypothesis_id,
            expected_version=body.expected_version,
        )
    )
