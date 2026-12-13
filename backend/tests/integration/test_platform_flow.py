"""The canonical data platform, exercised through the API with no model involved.

Exit gate of the milestone: a publication can be registered, versioned and represented with
claims and evidence, and the rules that make that record trustworthy hold from the outside.
"""

from typing import Any
from uuid import uuid4

from sqlalchemy import Engine, text

from app.domain.common.text import content_hash
from tests.integration.conftest import Lab, sha256_of


def _rows(owner_engine: Engine, sql: str, **parameters: Any) -> list[Any]:
    with owner_engine.connect() as connection:
        return list(connection.execute(text(sql), parameters))


# ------------------------------------------------------------------ the exit gate
def test_a_publication_is_registered_versioned_and_given_an_evidenced_claim(
    alpha: Lab, owner_engine: Engine
) -> None:
    paper = alpha.paper(
        identifiers=[{"scheme": "arxiv_id", "value": "arXiv:2301.04104v2"}],
        year=2023,
        license="arxiv-nonexclusive",
    )
    assert paper["identifiers"] == [{"scheme": "arxiv_id", "value": "2301.04104"}]

    version = alpha.version(paper["id"], "arXiv v2")
    assert version["content_hash"] == version["primary_asset"]["sha256"]
    assert "storage_key" not in version["primary_asset"]

    parse_run = alpha.parse_run(version["id"])
    assert parse_run["asset_id"] == version["primary_asset"]["id"]

    span = alpha.span(parse_run["id"], "reaches an FVD of “87.5” on robot\npushing")
    assert span["exact_text"] == "reaches an FVD of “87.5” on robot\npushing"
    assert span["normalized_text"] == 'reaches an FVD of "87.5" on robot pushing'
    assert span["content_hash"] == content_hash(span["normalized_text"])
    assert span["paper_version_id"] == version["id"]

    claim = alpha.claim(version["id"], [span["id"]], qualifiers=["on average"])
    assert claim["review_status"] == "proposed"
    assert claim["accepted"] is False
    assert claim["origin"] == "human_created"
    assert [link["verification_status"] for link in claim["evidence"]] == ["unverified"]

    path = f"{alpha.base}/claims/{claim['id']}"
    confirmed = alpha.reviewer.post(
        f"{path}/evidence/{claim['evidence'][0]['id']}/decision",
        {"confirmed": True, "note": "matches Table 3"},
        200,
    )
    assert confirmed["evidence"][0]["verification_status"] == "human_confirmed"
    assert confirmed["evidence"][0]["verifier_kind"] == "human"

    accepted = alpha.reviewer.post(f"{path}/reviews", {"to_status": "human_verified"}, 200)
    assert accepted["review_status"] == "human_verified"
    assert accepted["accepted"] is True
    assert [(r["from_status"], r["to_status"]) for r in accepted["reviews"]] == [
        ("proposed", "human_verified")
    ]

    # Everything is readable back by someone who may only read.
    assert alpha.viewer.get(path)["proposition"] == claim["proposition"]
    listed = alpha.viewer.get(f"{alpha.base}/claims?paper_version_id={version['id']}")
    assert [item["id"] for item in listed["items"]] == [claim["id"]]
    spans = alpha.viewer.get(f"{alpha.base}/paper-versions/{version['id']}/spans")
    assert [item["id"] for item in spans["items"]] == [span["id"]]

    # No extraction run exists: the whole record was produced without a model.
    runs = _rows(
        owner_engine,
        "SELECT count(*) FROM extraction_runs WHERE tenant_id = :tenant",
        tenant=alpha.tenant_id,
    )
    assert runs[0][0] == 0


def test_every_change_is_audited_and_queued_for_projection(
    alpha: Lab, owner_engine: Engine
) -> None:
    claim = alpha.accepted_claim()

    actions = [
        row.action
        for row in _rows(
            owner_engine,
            "SELECT action FROM audit_events WHERE tenant_id = :tenant ORDER BY id",
            tenant=alpha.tenant_id,
        )
    ]
    assert actions == [
        "tenant.provisioned",
        "user.registered",
        "user.registered",
        "user.registered",
        "user.registered",
        "workspace.created",
        "paper.registered",
        "paper_version.registered",
        "parse_run.registered",
        "evidence_span.created",
        "claim.created",
        "claim.evidence_verified",
        "claim.review_status_changed",
    ]
    outbox = _rows(
        owner_engine,
        "SELECT event_type, processed_at FROM outbox_events "
        "WHERE aggregate_id = :claim ORDER BY id",
        claim=claim["id"],
    )
    assert [(row.event_type, row.processed_at) for row in outbox] == [
        ("claim.created", None),
        ("claim.evidence_verified", None),
        ("claim.review_status_changed", None),
    ]
    history = _rows(
        owner_engine,
        "SELECT version_number, change_kind, review_status FROM claim_versions "
        "WHERE claim_id = :claim ORDER BY version_number",
        claim=claim["id"],
    )
    assert [tuple(row) for row in history] == [
        (1, "created", "proposed"),
        (2, "review:human_verified", "human_verified"),
    ]


# ------------------------------------------------------------------- idempotency
def test_registering_the_same_paper_twice_returns_the_first_one(alpha: Lab) -> None:
    identifiers = [{"scheme": "doi", "value": "https://doi.org/10.1234/EXAMPLE.1"}]
    first = alpha.paper(identifiers=identifiers)

    again = alpha.researcher.post(
        f"{alpha.base}/papers",
        {
            "title": "A different spelling of the title",
            "identifiers": [
                {"scheme": "doi", "value": "doi:10.1234/example.1"},
                {"scheme": "arxiv_id", "value": "2301.04104"},
            ],
        },
        expected=200,
    )

    assert again["id"] == first["id"]
    assert again["title"] == first["title"]
    # The second call taught the library one more identifier for the same paper.
    assert again["identifiers"] == [
        {"scheme": "arxiv_id", "value": "2301.04104"},
        {"scheme": "doi", "value": "10.1234/example.1"},
    ]
    assert len(alpha.viewer.get(f"{alpha.base}/papers")["items"]) == 1


def test_identifiers_of_two_different_papers_cannot_be_merged_by_accident(alpha: Lab) -> None:
    alpha.paper("First", identifiers=[{"scheme": "doi", "value": "10.1234/a"}])
    alpha.paper("Second", identifiers=[{"scheme": "arxiv_id", "value": "2301.00001"}])

    response = alpha.researcher.request(
        "POST",
        f"{alpha.base}/papers",
        {
            "title": "Third",
            "identifiers": [
                {"scheme": "doi", "value": "10.1234/a"},
                {"scheme": "arxiv_id", "value": "2301.00001"},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json()["code"] == "conflict"


def test_the_same_bytes_are_the_same_version_and_new_bytes_are_a_new_one(alpha: Lab) -> None:
    paper = alpha.paper()
    first = alpha.version(paper["id"], "arXiv v1")

    path = f"{alpha.base}/papers/{paper['id']}/versions"
    body = {"version_label": "re-upload", "source": "user_upload", "byte_size": 10}
    same = alpha.researcher.post(path, {**body, "sha256": first["content_hash"]}, expected=200)
    assert same["id"] == first["id"]
    assert same["version_label"] == "arXiv v1"

    # Identical label, different bytes: a different version (ontology §3.2).
    second = alpha.researcher.post(
        path,
        {
            "version_label": "arXiv v1",
            "source": "arxiv",
            "byte_size": 11,
            "sha256": sha256_of("other bytes"),
            "supersedes_version_id": first["id"],
        },
    )
    assert second["id"] != first["id"]
    assert second["supersedes_version_id"] == first["id"]
    assert len(alpha.viewer.get(path)["items"]) == 2


def test_the_same_bytes_cannot_belong_to_two_papers(alpha: Lab) -> None:
    version = alpha.version(alpha.paper("First")["id"])
    other = alpha.paper("Second")

    response = alpha.researcher.request(
        "POST",
        f"{alpha.base}/papers/{other['id']}/versions",
        {
            "version_label": "copy",
            "source": "user_upload",
            "byte_size": 10,
            "sha256": version["content_hash"],
        },
    )

    assert response.status_code == 409


# ---------------------------------------------------------- acceptance needs evidence
def test_a_claim_cannot_be_accepted_without_confirmed_evidence(alpha: Lab) -> None:
    claim, _ = alpha.evidenced_claim()

    response = alpha.reviewer.request(
        "POST", f"{alpha.base}/claims/{claim['id']}/reviews", {"to_status": "human_verified"}
    )

    assert response.status_code == 422
    assert response.json()["code"] == "invariant_violation"
    assert "I1" in response.json()["detail"]
    assert alpha.viewer.get(f"{alpha.base}/claims/{claim['id']}")["review_status"] == "proposed"


def test_evidence_from_another_paper_does_not_make_a_claim_acceptable(alpha: Lab) -> None:
    version = alpha.version(alpha.paper("Claimed paper")["id"])
    other_version = alpha.version(alpha.paper("Another paper")["id"])
    foreign_span = alpha.span(alpha.parse_run(other_version["id"])["id"])
    claim = alpha.claim(version["id"], [foreign_span["id"]])
    path = f"{alpha.base}/claims/{claim['id']}"
    alpha.reviewer.post(
        f"{path}/evidence/{claim['evidence'][0]['id']}/decision", {"confirmed": True}, 200
    )

    response = alpha.reviewer.request("POST", f"{path}/reviews", {"to_status": "human_verified"})

    assert response.status_code == 422
    assert "same paper version" in response.json()["detail"]


def test_rejecting_the_only_support_of_an_accepted_claim_puts_it_in_dispute(alpha: Lab) -> None:
    claim = alpha.accepted_claim()
    path = f"{alpha.base}/claims/{claim['id']}"

    after = alpha.reviewer.post(
        f"{path}/evidence/{claim['evidence'][0]['id']}/decision",
        {"confirmed": False, "note": "the sentence refers to Table 2"},
        200,
    )

    assert after["evidence"][0]["verification_status"] == "human_rejected"
    assert after["review_status"] == "disputed"
    assert after["accepted"] is False
    assert after["reviews"][-1]["reason"] == "the supporting evidence was rejected by a reviewer"


def test_review_follows_the_lifecycle_and_keeps_its_history(alpha: Lab) -> None:
    claim, _ = alpha.evidenced_claim()
    path = f"{alpha.base}/claims/{claim['id']}/reviews"

    skipped = alpha.reviewer.request("POST", path, {"to_status": "disputed", "reason": "why"})
    assert skipped.status_code == 409
    assert skipped.json()["code"] == "invalid_transition"

    machine = alpha.reviewer.request("POST", path, {"to_status": "machine_verified"})
    assert machine.status_code == 409

    no_reason = alpha.reviewer.request("POST", path, {"to_status": "rejected"})
    assert no_reason.status_code == 422

    alpha.reviewer.post(path, {"to_status": "rejected", "reason": "not what the paper says"}, 200)
    reopened = alpha.reviewer.post(path, {"to_status": "proposed", "reason": "new reading"}, 200)

    assert [(r["from_status"], r["to_status"]) for r in reopened["reviews"]] == [
        ("proposed", "rejected"),
        ("rejected", "proposed"),
    ]


def test_a_correction_creates_a_new_claim_and_keeps_the_original(alpha: Lab) -> None:
    original = alpha.accepted_claim()
    path = f"{alpha.base}/claims/{original['id']}"

    corrected = alpha.researcher.post(
        f"{path}/corrections",
        {
            "proposition": "Example Video Predictor reaches an FVD of 87.5 on BAIR robot pushing.",
            "reason": "name the dataset",
        },
    )

    assert corrected["id"] != original["id"]
    assert corrected["review_status"] == "proposed"
    # Evidence is carried over but has to be confirmed again for the new wording.
    assert [link["evidence_span_id"] for link in corrected["evidence"]] == [
        original["evidence"][0]["evidence_span_id"]
    ]
    assert [link["verification_status"] for link in corrected["evidence"]] == ["unverified"]

    kept = alpha.viewer.get(path)
    assert kept["proposition"] == original["proposition"]
    assert kept["superseded_by_id"] == corrected["id"]

    # The replaced claim is frozen: no second correction, no further review.
    again = alpha.researcher.request("POST", f"{path}/corrections", {"proposition": "Again."})
    assert again.status_code == 409
    review = alpha.reviewer.request(
        "POST", f"{path}/reviews", {"to_status": "disputed", "reason": "late"}
    )
    assert review.status_code == 409


def test_a_researchers_own_assertion_lives_in_a_project(alpha: Lab) -> None:
    project = alpha.researcher.post(
        f"{alpha.base}/projects", {"name": "Long-horizon drift", "research_focus": "rollouts"}
    )
    body = {
        "claim_type": "assumption",
        "proposition": "Drift grows faster in pixel space than in latent space.",
        "epistemic_status": "human_asserted",
    }

    without_project = alpha.researcher.request("POST", f"{alpha.base}/claims", body)
    assert without_project.status_code == 422

    claim = alpha.researcher.post(f"{alpha.base}/claims", {**body, "project_id": project["id"]})
    assert claim["paper_version_id"] is None

    # It is analysis, so it does not appear among the claims of the workspace library.
    assert alpha.viewer.get(f"{alpha.base}/claims")["items"] == []
    in_project = alpha.viewer.get(f"{alpha.base}/claims?project_id={project['id']}")
    assert [item["id"] for item in in_project["items"]] == [claim["id"]]


def test_a_project_selects_papers_from_the_workspace_library(alpha: Lab) -> None:
    paper = alpha.paper(identifiers=[{"scheme": "doi", "value": "10.1234/selected"}])
    alpha.paper("Not selected")
    project = alpha.researcher.post(f"{alpha.base}/projects", {"name": "Benchmarks"})
    path = f"{alpha.base}/projects/{project['id']}/papers"

    alpha.researcher.put(f"{path}/{paper['id']}")
    alpha.researcher.put(f"{path}/{paper['id']}")  # repeating the call changes nothing

    selected = alpha.viewer.get(path)["items"]
    assert [(item["id"], item["identifiers"]) for item in selected] == [
        (paper["id"], [{"scheme": "doi", "value": "10.1234/selected"}])
    ]
    assert alpha.researcher.request("PUT", f"{path}/{uuid4()}").status_code == 404


# -------------------------------------------------------------------- access control
def test_roles_limit_what_a_user_can_do(alpha: Lab) -> None:
    claim, span = alpha.evidenced_claim()
    claims = f"{alpha.base}/claims"
    decision = f"{claims}/{claim['id']}/evidence/{claim['evidence'][0]['id']}/decision"

    def status(api: Any, method: str, path: str, body: Any = None) -> int:
        return int(api.request(method, path, body).status_code)

    # A viewer reads and nothing else.
    assert status(alpha.viewer, "GET", f"{claims}/{claim['id']}") == 200
    assert status(alpha.viewer, "POST", f"{alpha.base}/papers", {"title": "X"}) == 403
    assert status(alpha.viewer, "POST", decision, {"confirmed": True}) == 403

    # A researcher writes but does not review their own work.
    assert status(alpha.researcher, "POST", decision, {"confirmed": True}) == 403
    review = {"to_status": "rejected", "reason": "no"}
    assert status(alpha.researcher, "POST", f"{claims}/{claim['id']}/reviews", review) == 403

    # A reviewer reviews but does not add content.
    assert status(alpha.reviewer, "POST", f"{alpha.base}/papers", {"title": "X"}) == 403
    new_claim = {
        "claim_type": "limitation",
        "proposition": "Only evaluated at 64x64.",
        "epistemic_status": "author_reported",
        "paper_version_id": claim["paper_version_id"],
        "evidence": [{"evidence_span_id": span["id"]}],
    }
    assert status(alpha.reviewer, "POST", claims, new_claim) == 403
    assert status(alpha.reviewer, "POST", decision, {"confirmed": True}) == 200

    # Only administrators create workspaces.
    workspace = {"organization_id": str(alpha.organization_id), "name": "Second"}
    assert status(alpha.researcher, "POST", "/workspaces", workspace) == 403
    assert status(alpha.admin, "POST", "/workspaces", workspace) == 201


def test_unknown_identities_are_not_signed_in(alpha: Lab) -> None:
    from tests.integration.conftest import Api

    stranger = Api(alpha.admin._client, "nobody")

    response = stranger.request("GET", "/me")

    assert response.status_code == 401
    assert response.json()["code"] == "unauthenticated"


def test_me_describes_the_caller(alpha: Lab) -> None:
    me = alpha.reviewer.get("/me")

    assert me["tenant_id"] == str(alpha.tenant_id)
    assert me["display_name"] == "Alpha Reviewer"
    [role] = me["roles"]
    assert role["organization_id"] == str(alpha.organization_id)
    assert role["role"] == "reviewer"
    assert role["permissions"] == ["read", "review"]


# ------------------------------------------------------------------ tenant isolation
def test_one_tenant_cannot_see_or_touch_another_tenants_records(alpha: Lab, beta: Lab) -> None:
    claim = alpha.accepted_claim()
    version_id = claim["paper_version_id"]
    span_id = claim["evidence"][0]["evidence_span_id"]

    # Beta's administrator holds every permission, but only inside beta.
    intruder = beta.admin
    for path in (
        alpha.base,
        f"{alpha.base}/papers",
        f"{alpha.base}/claims/{claim['id']}",
        f"{alpha.base}/spans/{span_id}",
        f"{alpha.base}/paper-versions/{version_id}",
    ):
        response = intruder.request("GET", path)
        assert response.status_code == 404, path

    # Alpha's identifiers are just as invisible from inside beta's own workspace.
    assert intruder.request("GET", f"{beta.base}/claims/{claim['id']}").status_code == 404
    assert intruder.request("GET", f"{beta.base}/spans/{span_id}").status_code == 404
    stolen = intruder.request(
        "POST",
        f"{beta.base}/claims",
        {
            "claim_type": "background",
            "proposition": "Borrowed evidence.",
            "epistemic_status": "author_reported",
            "paper_version_id": version_id,
            "evidence": [{"evidence_span_id": span_id}],
        },
    )
    assert stolen.status_code == 404

    assert [item["id"] for item in intruder.get("/workspaces")["items"]] == [str(beta.workspace_id)]
    assert intruder.get(f"{beta.base}/papers")["items"] == []


def test_the_same_identifier_can_exist_in_two_tenants(alpha: Lab, beta: Lab) -> None:
    """Nothing is shared across tenants (decision OQ-1), not even the fact of having a paper."""
    identifiers = [{"scheme": "arxiv_id", "value": "2301.04104"}]

    in_alpha = alpha.paper(identifiers=identifiers)
    in_beta = beta.paper(identifiers=identifiers)

    assert in_alpha["id"] != in_beta["id"]
    same_bytes = sha256_of("the same pdf")
    assert alpha.version(in_alpha["id"], sha256=same_bytes)["content_hash"] == same_bytes
    assert beta.version(in_beta["id"], sha256=same_bytes)["content_hash"] == same_bytes


# ------------------------------------------------------------------------ validation
def test_requests_are_validated_before_anything_is_stored(alpha: Lab) -> None:
    version = alpha.version(alpha.paper()["id"])
    parse_run = alpha.parse_run(version["id"])
    spans = f"{alpha.base}/parse-runs/{parse_run['id']}/spans"
    text_span = {"span_kind": "text", "page_start": 1, "page_end": 1, "exact_text": "x"}

    def rejected(path: str, body: dict[str, Any]) -> bool:
        return alpha.researcher.request("POST", path, body).status_code == 422

    # A text span needs offsets; pages must exist in the document; unknown fields are refused.
    assert rejected(spans, text_span)
    assert rejected(spans, {**text_span, "char_start": 0, "char_end": 1, "page_end": 13})
    assert rejected(spans, {**text_span, "char_start": 0, "char_end": 1, "tenant_id": "x"})
    # The backend computes comparison text; a caller cannot supply it.
    assert rejected(spans, {**text_span, "char_start": 0, "char_end": 1, "normalized_text": "y"})
    assert rejected(f"{alpha.base}/papers", {"title": "  "})
    assert rejected(
        f"{alpha.base}/papers",
        {"title": "T", "identifiers": [{"scheme": "doi", "value": "not-a-doi"}]},
    )
    assert rejected(
        f"{alpha.base}/papers/{version['paper_id']}/versions",
        {"version_label": "v", "source": "arxiv", "byte_size": 1, "sha256": "abc"},
    )
