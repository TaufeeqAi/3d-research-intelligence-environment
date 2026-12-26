"""Workflow A end to end: upload, the worker's stages, and what ends up in the canonical store.

The exit gate of scientific ingestion:
* repeated ingestion does not duplicate canonical records;
* every accepted claim resolves to the correct paper version and source location;
* failures can be retried by stage.

The worker runs in-process against the test database, with the rule-based extractor and a
stand-in for the independent support check (V3), so no model is called.
"""

from collections.abc import Callable, Sequence
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy import Engine, text

from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.application.ports import Extractor, SupportVerifier
from app.domain.ai.budget import TokenBudget
from app.domain.documents.parsed import ParsedDocument
from app.domain.extraction.contracts import (
    ExtractionOutcome,
    ExtractorIdentity,
    SupportQuestion,
    SupportVerdict,
    VerifierIdentity,
)
from app.domain.extraction.schema import ExtractedClaim, PaperExtraction, Quote
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import Worker
from tests.integration.conftest import Lab, as_tenant
from tests.support.pdf import sample_paper


# ------------------------------------------------------------------------- stand-ins
class AlwaysSupported:
    """V3 stand-in: every located, numerically consistent item is judged supported."""

    @property
    def identity(self) -> VerifierIdentity:
        return VerifierIdentity("test:always-supported", "1")

    def check(
        self, questions: Sequence[SupportQuestion], *, budget: TokenBudget
    ) -> list[SupportVerdict]:
        return [SupportVerdict(q.key, "supported", "stand-in") for q in questions]


class Unavailable:
    """An extractor whose provider is down."""

    def __init__(self) -> None:
        self.calls = 0

    @property
    def identity(self) -> ExtractorIdentity:
        return BuiltinExtractor().identity

    def extract(self, document: ParsedDocument, *, token_budget: int) -> ExtractionOutcome:
        self.calls += 1
        raise IngestionFailure(FailureClass.PROVIDER_ERROR, "the provider is overloaded")


class MakesThingsUp:
    """An extractor whose quotations are not in the paper."""

    @property
    def identity(self) -> ExtractorIdentity:
        return ExtractorIdentity(
            provider="test", model_name="inventive", model_version="1", prompt_name="none",
            prompt_version="1", prompt_template="", settings={},
        )  # fmt: skip

    def extract(self, document: ParsedDocument, *, token_budget: int) -> ExtractionOutcome:
        claim = ExtractedClaim(
            claim_type="empirical_finding",
            proposition="WorldSim solves video prediction.",
            epistemic_status="measured",
            quotes=[Quote(text="WorldSim solves video prediction for every dataset.", page=1)],
        )
        return ExtractionOutcome(
            extraction=PaperExtraction(
                title=None, research_questions=[], claims=[claim], entities=[], results=[]
            ),
            input_tokens=0,
            output_tokens=0,
            cost_estimate_usd=None,
        )


type Drain = Callable[..., None]


@pytest.fixture
def drain(app_engine: Engine, object_root: Path) -> Drain:
    """Run a worker until no work is left."""

    def run(
        extractor: Extractor | None = None,
        verifier: SupportVerifier | None = None,
        *,
        max_attempts: int = 3,
    ) -> None:
        store = FilesystemBlobStore(object_root)
        pipeline = IngestionPipeline(
            PostgresUnitOfWorkFactory(app_engine),
            lambda tenant_id: TenantScopedStore(store, tenant_id),
            PdfLayoutParser(),
            extractor or BuiltinExtractor(),
            verifier,
            PipelineSettings(max_attempts=max_attempts, indexing_poll_seconds=0),
        )
        Worker(
            PostgresWorkQueue(app_engine), pipeline, worker_id="test-worker",
            lease_seconds=300, poll_seconds=0.01,
        ).run(drain=True)  # fmt: skip

    return run


def _upload(lab: Lab, data: bytes | None = None, expected: int = 201, **form: str) -> Any:
    return lab.researcher.upload(f"{lab.base}/uploads", data or sample_paper(), expected, **form)


def _job(lab: Lab, job_id: str) -> dict[str, Any]:
    return lab.viewer.get(f"{lab.base}/ingestion-jobs/{job_id}")  # type: ignore[no-any-return]


def _counts(engine: Engine, lab: Lab) -> dict[str, int]:
    tables = ("claims", "claim_evidence", "source_spans", "entities", "entity_mentions",
              "research_questions", "experiments", "results", "result_evidence", "parse_runs",
              "document_sections", "document_tables", "condition_sets", "conditions")  # fmt: skip
    with engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        return {
            table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
            for table in tables
        }


# ----------------------------------------------------------------------------- tests
def test_an_uploaded_paper_becomes_verified_claims_with_resolvable_evidence(
    alpha: Lab, drain: Drain
) -> None:
    data = sample_paper()
    upload = _upload(alpha, data, doi="10.5555/WorldSim.2026")
    assert upload["created"] is True
    assert upload["job"]["state"] == "UPLOADED"
    version_id = upload["version"]["id"]

    drain(verifier=AlwaysSupported())

    job = _job(alpha, upload["job"]["id"])
    assert job["state"] == "COMPLETED", job
    assert job["finished_at"] is not None
    outputs = job["stage_outputs"]
    assert outputs["checksum_verified"] is True
    assert outputs["verification_summary"]["located_share"] == 1.0

    # Bibliographic details come from the document when nobody typed them.
    paper = alpha.viewer.get(f"{alpha.base}/papers/{upload['paper_id']}")
    assert paper["title"] == "WorldSim: Latent Video World Models"
    assert {"scheme": "doi", "value": "10.5555/worldsim.2026"} in paper["identifiers"]

    # The stored file is served back unchanged.
    asset_id = upload["version"]["primary_asset"]["id"]
    content = alpha.viewer.request("GET", f"{alpha.base}/assets/{asset_id}/content")
    assert content.status_code == 200
    assert content.content == data

    # Structure of the parse.
    [parse_run] = alpha.viewer.get(f"{alpha.base}/paper-versions/{version_id}/parse-runs")["items"]
    assert parse_run["page_count"] == 2
    structure = alpha.viewer.get(f"{alpha.base}/parse-runs/{parse_run['id']}/structure")
    assert [s["heading_text"] for s in structure["sections"]][1:4] == [
        "Abstract", "Introduction", "Method",
    ]  # fmt: skip
    assert [t["label"] for t in structure["tables"]] == ["Table 1"]

    # Provenance of the extraction.
    [run] = alpha.viewer.get(f"{alpha.base}/paper-versions/{version_id}/extraction-runs")["items"]
    assert run["status"] == "succeeded"
    assert (run["provider"], run["model_name"]) == ("builtin", "builtin-rules")
    assert run["parse_run_id"] == parse_run["id"]
    assert run["report"]["claim_count"] == 5

    # Accepted claims: each resolves to this version and to its exact place in the file.
    claims = alpha.viewer.get(f"{alpha.base}/claims?paper_version_id={version_id}")["items"]
    accepted = [c for c in claims if c["accepted"]]
    assert len(claims) == 5
    assert len(accepted) == 5
    for summary in accepted:
        claim = alpha.viewer.get(f"{alpha.base}/claims/{summary['id']}")
        assert claim["review_status"] == "machine_verified"
        assert claim["origin"] == "extracted"
        assert claim["reviews"][0]["actor"] == "system"
        [link] = claim["evidence"]
        assert link["verification_status"] == "support_verified"
        assert link["verification_details"]["V1"]["outcome"] == "passed"
        resolution = alpha.viewer.get(f"{alpha.base}/spans/{link['evidence_span_id']}/resolution")
        assert resolution["resolved"] is True, resolution
        assert [r["rule"] for r in resolution["rules"]] == ["R1", "R2", "R3", "R4"]
        assert resolution["span"]["paper_version_id"] == version_id

    # Results: own measurements are accepted; a value of unclear origin waits for a person.
    results = alpha.viewer.get(f"{alpha.base}/paper-versions/{version_id}/results")["items"]
    by_row = {(r["subject"]["canonical_name"] if r["subject"] else None, r["metric"]
               ["canonical_name"]): r for r in results}  # fmt: skip
    assert by_row[("WorldSim", "FVD")]["review_status"] == "machine_verified"
    assert by_row[("WorldSim", "FVD")]["value_numeric"] == 94.1
    assert by_row[("WorldSim", "FVD")]["value_matches_evidence"] is True
    assert by_row[(None, "FVD")]["review_status"] == "proposed"  # the baseline row
    conditions = {c["key"]: c for c in by_row[("WorldSim", "FVD")]["experiment"]["conditions"]}
    assert set(conditions) == {"dataset", "split", "metric_implementation"}
    assert conditions["metric_implementation"]["value_source"] == "not_reported"
    [cell_link] = by_row[("WorldSim", "FVD")]["evidence"]
    cell = alpha.viewer.get(f"{alpha.base}/spans/{cell_link['evidence_span_id']}/resolution")
    assert cell["span"]["span_kind"] == "table_cell"
    assert cell["resolved"] is True

    questions = alpha.viewer.get(f"{alpha.base}/paper-versions/{version_id}/research-questions")
    assert len(questions["items"]) == 2

    entities = alpha.viewer.get(f"{alpha.base}/entities?entity_type=metric")["items"]
    assert {e["canonical_name"] for e in entities} == {"FVD", "PSNR"}
    assert all(e["mention_count"] >= 1 for e in entities)


def test_repeated_ingestion_does_not_duplicate_records(
    alpha: Lab, drain: Drain, app_engine: Engine
) -> None:
    upload = _upload(alpha)
    drain(verifier=AlwaysSupported())
    before = _counts(app_engine, alpha)
    assert before["claims"] == 5

    # The same bytes again: the existing version and job come back, nothing is stored.
    again = _upload(alpha, expected=200)
    assert again["created"] is False
    assert again["version"]["id"] == upload["version"]["id"]
    assert again["job"]["id"] == upload["job"]["id"]

    # Ingesting the version again reuses the parse and the extraction.
    path = f"{alpha.base}/paper-versions/{upload['version']['id']}/ingestion-jobs"
    job = alpha.researcher.post(path, None)
    alpha.researcher.post(path, None, expected=409)  # one unfinished job per version
    drain(verifier=AlwaysSupported())
    finished = _job(alpha, job["id"])
    assert finished["state"] == "COMPLETED"
    assert finished["stage_outputs"]["parse_reused"] is True
    assert finished["stage_outputs"]["extraction_reused"] is True
    assert _counts(app_engine, alpha) == before


def test_a_failed_job_is_retried_from_the_stage_that_failed(
    alpha: Lab, drain: Drain, app_engine: Engine
) -> None:
    upload = _upload(alpha)
    unavailable = Unavailable()
    drain(extractor=unavailable, max_attempts=1)

    failed = _job(alpha, upload["job"]["id"])
    assert failed["state"] == "FAILED"
    assert (failed["failed_stage"], failed["failure_class"]) == ("EXTRACTING", "provider_error")
    assert unavailable.calls == 1
    parse_run_id = failed["stage_outputs"]["parse_run_id"]
    forbidden = alpha.viewer.request(
        "POST", f"{alpha.base}/ingestion-jobs/{upload['job']['id']}/retry"
    )
    assert forbidden.status_code == 403

    retried = alpha.researcher.post(
        f"{alpha.base}/ingestion-jobs/{upload['job']['id']}/retry", None, expected=200
    )
    assert retried["state"] == "RETRY_PENDING"
    drain()
    done = _job(alpha, upload["job"]["id"])
    assert done["state"] == "COMPLETED"
    # Parsing was not repeated: the retry resumed at extraction with the same parse.
    assert done["stage_outputs"]["parse_run_id"] == parse_run_id
    assert _counts(app_engine, alpha)["parse_runs"] == 1
    runs = alpha.viewer.get(
        f"{alpha.base}/paper-versions/{upload['version']['id']}/extraction-runs"
    )["items"]
    assert sorted(run["status"] for run in runs) == ["failed", "succeeded"]
    alpha.researcher.post(
        f"{alpha.base}/ingestion-jobs/{upload['job']['id']}/retry", None, expected=409
    )


def test_a_transient_failure_is_retried_automatically(alpha: Lab, drain: Drain) -> None:
    upload = _upload(alpha)
    drain(extractor=Unavailable(), max_attempts=3)
    waiting = _job(alpha, upload["job"]["id"])
    assert waiting["state"] == "RETRY_PENDING"
    assert waiting["attempt_count"] == 1
    assert waiting["available_at"] > waiting["created_at"]
    # Not picked up again before its backoff has passed.
    alpha.researcher.post(f"{alpha.base}/ingestion-jobs/{upload['job']['id']}/cancel", None, 200)


def test_a_document_that_does_not_match_its_extraction_waits_for_review(
    alpha: Lab, drain: Drain
) -> None:
    upload = _upload(alpha)
    job_path = f"{alpha.base}/ingestion-jobs/{upload['job']['id']}"
    drain(extractor=MakesThingsUp(), verifier=AlwaysSupported())
    held = _job(alpha, upload["job"]["id"])
    assert held["state"] == "NEEDS_REVIEW"
    assert held["error"]["located_share"] == 0.0

    assert alpha.researcher.request("POST", f"{job_path}/approve").status_code == 403
    approved = alpha.reviewer.post(f"{job_path}/approve", None, expected=200)
    assert approved["state"] == "PERSISTING"
    drain(extractor=MakesThingsUp(), verifier=AlwaysSupported())
    assert _job(alpha, upload["job"]["id"])["state"] == "COMPLETED"

    # Approval lets the items in, but nothing unsupported becomes accepted.
    claims = alpha.viewer.get(f"{alpha.base}/claims?paper_version_id={upload['version']['id']}")[
        "items"
    ]
    assert [(c["review_status"], c["accepted"]) for c in claims] == [("proposed", False)]
    [run] = alpha.viewer.get(
        f"{alpha.base}/paper-versions/{upload['version']['id']}/extraction-runs"
    )["items"]
    assert run["report"]["unresolved"][0]["kind"] == "claim"


def test_without_an_independent_check_nothing_is_machine_verified(alpha: Lab, drain: Drain) -> None:
    upload = _upload(alpha)
    drain(verifier=None)
    claims = alpha.viewer.get(f"{alpha.base}/claims?paper_version_id={upload['version']['id']}")[
        "items"
    ]
    assert claims
    assert all(c["review_status"] == "proposed" for c in claims)
    claim = alpha.viewer.get(f"{alpha.base}/claims/{claims[0]['id']}")
    assert claim["evidence"][0]["verification_status"] == "locator_verified"


def test_a_cancelled_job_is_not_processed(alpha: Lab, drain: Drain) -> None:
    upload = _upload(alpha)
    cancelled = alpha.researcher.post(
        f"{alpha.base}/ingestion-jobs/{upload['job']['id']}/cancel", None, expected=200
    )
    assert cancelled["state"] == "CANCELLED"
    drain()
    assert _job(alpha, upload["job"]["id"])["state"] == "CANCELLED"
    jobs = alpha.viewer.get(f"{alpha.base}/ingestion-jobs?state=CANCELLED")["items"]
    assert [j["id"] for j in jobs] == [upload["job"]["id"]]


def test_uploads_are_checked_before_anything_is_stored(alpha: Lab) -> None:
    not_pdf = alpha.researcher.upload(f"{alpha.base}/uploads", b"hello", expected=422)
    assert not_pdf["code"] == "invalid_input"
    too_large = alpha.researcher.upload(
        f"{alpha.base}/uploads", b"%PDF-1.7\n" + b"0" * (2 * 1024 * 1024), expected=413
    )
    assert too_large["code"] == "payload_too_large"
    assert alpha.viewer.get(f"{alpha.base}/ingestion-jobs")["items"] == []
    alpha.viewer.upload(f"{alpha.base}/uploads", sample_paper(), expected=403)


def test_ingestion_stays_inside_its_tenant(alpha: Lab, beta: Lab, drain: Drain) -> None:
    upload = _upload(alpha)
    drain(verifier=AlwaysSupported())
    job_id = upload["job"]["id"]
    asset_id = upload["version"]["primary_asset"]["id"]
    beta.admin.get(f"{beta.base}/ingestion-jobs/{job_id}", expected=404)
    beta.admin.get(f"{alpha.base}/ingestion-jobs/{job_id}", expected=404)
    beta.admin.get(f"{alpha.base}/assets/{asset_id}/content", expected=404)
    # The same file in another tenant is a separate version with its own records.
    other = _upload(beta)
    assert other["created"] is True
    assert other["version"]["id"] != upload["version"]["id"]
    beta.researcher.post(f"{beta.base}/ingestion-jobs/{other['job']['id']}/cancel", None, 200)


def test_the_work_queue_finds_work_across_tenants_only_through_its_functions(
    alpha: Lab, beta: Lab, app_engine: Engine
) -> None:
    first = _upload(alpha)
    second = _upload(beta)
    queue = PostgresWorkQueue(app_engine)
    claimed = set()
    # A short lease, so anything else this probe takes is soon available to real workers.
    while (job := queue.claim_job("probe", 1)) is not None:
        claimed.add((job.job_id, job.tenant_id))
    assert {
        (UUID(first["job"]["id"]), alpha.tenant_id),
        (UUID(second["job"]["id"]), beta.tenant_id),
    } <= claimed
    # Without a tenant, the application role sees no jobs at all.
    with app_engine.begin() as connection:
        assert connection.execute(text("SELECT count(*) FROM ingestion_jobs")).scalar_one() == 0
    for lab, upload in ((alpha, first), (beta, second)):
        lab.researcher.post(f"{lab.base}/ingestion-jobs/{upload['job']['id']}/cancel", None, 200)


def _deliver_everything(queue: PostgresWorkQueue) -> None:
    while events := queue.claim_events("relay", 200, 60):
        for event in events:
            queue.complete_event(event.id, "relay", None)


def test_outbox_events_of_one_aggregate_are_delivered_in_order(
    alpha: Lab, app_engine: Engine
) -> None:
    queue = PostgresWorkQueue(app_engine)
    _deliver_everything(queue)
    claim = alpha.accepted_claim()  # created, evidence confirmed, reviewed: one aggregate

    delivered: list[str] = []
    while True:
        batch = [
            e for e in queue.claim_events("relay", 200, 60)
            if e.aggregate_id == UUID(claim["id"])
        ]  # fmt: skip
        if not batch:
            break
        # While one event of the claim is undelivered, the later ones are held back.
        assert len(batch) == 1
        delivered.append(batch[0].event_type)
        queue.complete_event(batch[0].id, "relay", None)
    assert len(delivered) >= 3
    assert delivered[0] == "claim.created"
    _deliver_everything(queue)


def test_a_failed_delivery_is_retried_later(alpha: Lab, app_engine: Engine) -> None:
    queue = PostgresWorkQueue(app_engine)
    _deliver_everything(queue)
    alpha.paper()
    [event] = [e for e in queue.claim_events("relay", 50, 60) if e.tenant_id == alpha.tenant_id]
    queue.complete_event(event.id, "relay", "projection unavailable")
    # Backed off: not available again right away.
    assert all(e.id != event.id for e in queue.claim_events("relay", 50, 60))
