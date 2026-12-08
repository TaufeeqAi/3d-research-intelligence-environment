from datetime import UTC, datetime
from uuid import UUID, uuid4

import pytest

from app.domain.claims.models import (
    ALLOWED_TRANSITIONS,
    Claim,
    ClaimEvidence,
    can_transition,
    has_accepting_evidence,
    require_acceptable,
)
from app.domain.common.errors import InvalidInputError, InvariantViolationError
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

NOW = datetime(2026, 12, 8, tzinfo=UTC)
VERSION = uuid4()


def paper_claim(**overrides: object) -> Claim:
    arguments: dict[str, object] = {
        "tenant_id": uuid4(),
        "workspace_id": uuid4(),
        "claim_type": ClaimType.EMPIRICAL_FINDING,
        "proposition": "The model reaches an FVD of 87.5 on the benchmark.",
        "epistemic_status": EpistemicStatus.MEASURED,
        "paper_version_id": VERSION,
        "project_id": None,
        "created_at": NOW,
        "created_by": uuid4(),
    }
    arguments.update(overrides)
    return Claim.create_by_human(**arguments)  # type: ignore[arg-type]


def link(
    claim: Claim,
    *,
    role: EvidenceRole = EvidenceRole.SUPPORT,
    confirmed: bool | None = None,
) -> ClaimEvidence:
    evidence = ClaimEvidence.create(
        claim=claim, evidence_span_id=uuid4(), evidence_role=role, created_at=NOW, created_by=None
    )
    if confirmed is None:
        return evidence
    return evidence.decided_by_human(confirmed=confirmed, reviewer_id=uuid4(), note=None, at=NOW)


# ------------------------------------------------------------------------ creation
def test_a_new_claim_is_always_proposed_and_human_created() -> None:
    claim = paper_claim(proposition="  Padded.  ", qualifiers=[" on average ", ""])

    assert claim.review_status is ReviewStatus.PROPOSED
    assert claim.origin is Origin.HUMAN_CREATED
    assert claim.proposition == "Padded."
    assert claim.qualifiers == ("on average",)


def test_a_claim_from_a_paper_needs_its_paper_version() -> None:
    with pytest.raises(InvalidInputError, match="paper version"):
        paper_claim(paper_version_id=None)


def test_a_claim_from_a_paper_belongs_to_the_workspace_not_a_project() -> None:
    with pytest.raises(InvalidInputError, match="workspace library"):
        paper_claim(project_id=uuid4())


def test_a_human_assertion_belongs_to_a_project_and_has_no_paper() -> None:
    claim = paper_claim(
        epistemic_status=EpistemicStatus.HUMAN_ASSERTED, paper_version_id=None, project_id=uuid4()
    )
    assert not claim.requires_evidence_to_be_accepted

    with pytest.raises(InvalidInputError, match="project"):
        paper_claim(epistemic_status=EpistemicStatus.HUMAN_ASSERTED, paper_version_id=None)
    with pytest.raises(InvalidInputError, match="project"):
        paper_claim(epistemic_status=EpistemicStatus.HUMAN_ASSERTED, project_id=uuid4())


def test_users_cannot_create_system_inferred_claims() -> None:
    with pytest.raises(InvalidInputError, match="system"):
        paper_claim(epistemic_status=EpistemicStatus.SYSTEM_INFERRED)


def test_a_claim_needs_a_proposition() -> None:
    with pytest.raises(InvalidInputError, match="proposition"):
        paper_claim(proposition="   ")


# --------------------------------------------------------------------- transitions
def test_the_review_lifecycle_matches_the_ontology() -> None:
    allowed = {
        (current.value, target.value)
        for current, targets in ALLOWED_TRANSITIONS.items()
        for target in targets
    }
    assert allowed == {
        ("proposed", "machine_verified"),
        ("proposed", "human_verified"),
        ("proposed", "rejected"),
        ("machine_verified", "human_verified"),
        ("machine_verified", "disputed"),
        ("human_verified", "disputed"),
        ("disputed", "human_verified"),
        ("disputed", "rejected"),
        ("rejected", "proposed"),
    }


def test_only_a_verifier_can_mark_machine_verified() -> None:
    proposed, machine = ReviewStatus.PROPOSED, ReviewStatus.MACHINE_VERIFIED
    assert can_transition(proposed, machine, ActorKind.SYSTEM)
    assert not can_transition(proposed, machine, ActorKind.USER)


def test_a_verifier_cannot_make_human_decisions() -> None:
    assert not can_transition(ReviewStatus.PROPOSED, ReviewStatus.HUMAN_VERIFIED, ActorKind.SYSTEM)
    assert not can_transition(ReviewStatus.PROPOSED, ReviewStatus.REJECTED, ActorKind.SYSTEM)
    assert can_transition(ReviewStatus.HUMAN_VERIFIED, ReviewStatus.DISPUTED, ActorKind.SYSTEM)


def test_skipping_steps_is_not_allowed() -> None:
    assert not can_transition(ReviewStatus.PROPOSED, ReviewStatus.DISPUTED, ActorKind.USER)
    assert not can_transition(ReviewStatus.REJECTED, ReviewStatus.HUMAN_VERIFIED, ActorKind.USER)
    assert not can_transition(ReviewStatus.HUMAN_VERIFIED, ReviewStatus.PROPOSED, ActorKind.USER)


# ------------------------------------------------------------------- invariant I1
def versions(*links: ClaimEvidence, version: UUID = VERSION) -> list[tuple[ClaimEvidence, UUID]]:
    return [(item, version) for item in links]


def test_confirmed_support_from_the_same_version_allows_acceptance() -> None:
    claim = paper_claim()
    assert has_accepting_evidence(claim, versions(link(claim, confirmed=True)))
    require_acceptable(claim, versions(link(claim, confirmed=True)))


@pytest.mark.parametrize(
    "evidence",
    [
        pytest.param(lambda claim: [], id="no evidence"),
        pytest.param(lambda claim: [link(claim)], id="unverified"),
        pytest.param(lambda claim: [link(claim, confirmed=False)], id="rejected"),
        pytest.param(
            lambda claim: [link(claim, role=EvidenceRole.CONTEXT, confirmed=True)], id="context"
        ),
        pytest.param(
            lambda claim: [link(claim, role=EvidenceRole.REFUTE, confirmed=True)], id="refuting"
        ),
    ],
)
def test_anything_less_does_not(evidence: object) -> None:
    claim = paper_claim()
    with pytest.raises(InvariantViolationError, match="I1"):
        require_acceptable(claim, versions(*evidence(claim)))  # type: ignore[operator]


def test_support_from_another_paper_version_does_not_count() -> None:
    claim = paper_claim()
    elsewhere = versions(link(claim, confirmed=True), version=uuid4())
    assert not has_accepting_evidence(claim, elsewhere)


def test_a_human_assertion_can_be_accepted_without_paper_evidence() -> None:
    claim = paper_claim(
        epistemic_status=EpistemicStatus.HUMAN_ASSERTED, paper_version_id=None, project_id=uuid4()
    )
    require_acceptable(claim, [])


def test_a_human_decision_records_who_decided_and_when() -> None:
    claim = paper_claim()
    reviewer = uuid4()
    decided = link(claim).decided_by_human(
        confirmed=True, reviewer_id=reviewer, note="matches Table 3", at=NOW
    )

    assert decided.verification_status is VerificationStatus.HUMAN_CONFIRMED
    assert decided.verifier_kind is VerifierKind.HUMAN
    assert decided.verifier_id == str(reviewer)
    assert decided.checked_at == NOW
    assert decided.verification_details["V4"]["outcome"] == "passed"
