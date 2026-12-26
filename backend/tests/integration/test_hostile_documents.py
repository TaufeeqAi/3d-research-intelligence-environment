"""Hostile files in the whole system: the upload, the worker, the job and what a person sees.

What the parser does with each file is tested one by one in ``tests/unit/test_hostile_documents``
and what the parser process may do in ``tests/unit/test_parser_sandbox``. Here the question is
what becomes of the others: a file that breaks the parser, or the worker itself, must cost only
its own job (SEC-UC-6), and a reader must learn when a page has text that nobody can see.
"""

import contextlib
import json
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pytest
from sqlalchemy import Engine, text

from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.domain.documents.parsed import HiddenReason, ParsedDocument
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.extraction.model import ModelExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.parsing.sandbox import SandboxedPdfParser
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import Worker
from tests.integration.conftest import Lab
from tests.support.hostile_pdfs import (
    HIDDEN_TEXT,
    HOSTILE_FILES,
    SECRET,
    VISIBLE,
    endless_work,
    one_page,
    scanned_page,
)
from tests.support.obedient_model import ObedientModel
from tests.support.pdf import sample_paper

type MakeWorker = Callable[..., Worker]


@pytest.fixture
def worker(app_engine: Engine, object_root: Path) -> MakeWorker:
    def make(parser: Any = None, extractor: Any = None, *, attempts: int = 3) -> Worker:
        store = FilesystemBlobStore(object_root)
        pipeline = IngestionPipeline(
            PostgresUnitOfWorkFactory(app_engine),
            lambda tenant_id: TenantScopedStore(store, tenant_id),
            parser or PdfLayoutParser(),
            extractor or BuiltinExtractor(),
            None,
            PipelineSettings(max_attempts=attempts, indexing_poll_seconds=0),
        )
        return Worker(
            PostgresWorkQueue(app_engine), pipeline, worker_id="test-worker",
            lease_seconds=300, poll_seconds=0.01,
        )  # fmt: skip

    return make


def _upload(lab: Lab, data: bytes, expected: int = 201, **form: str) -> Any:
    return lab.researcher.upload(f"{lab.base}/uploads", data, expected, **form)


def _job(lab: Lab, upload: Any) -> dict[str, Any]:
    return lab.viewer.get(f"{lab.base}/ingestion-jobs/{upload['job']['id']}")  # type: ignore[no-any-return]


def test_hostile_files_fail_alone_and_say_why(alpha: Lab, worker: MakeWorker) -> None:
    """One file of each kind, between two ordinary papers, through the real parser process."""
    chosen = [
        (file, data)
        for file in HOSTILE_FILES.values()
        if file.failure is not None and b"%PDF-" in (data := file.build())[:1024]
    ][::6]
    assert len(chosen) >= 4
    first = _upload(alpha, sample_paper(marker="first"))
    hostile = [_upload(alpha, data) for _, data in chosen]
    stuck = _upload(alpha, endless_work())
    last = _upload(alpha, sample_paper(marker="last"))

    worker(SandboxedPdfParser(timeout_seconds=8, max_pages=50), attempts=1).run(drain=True)

    assert [_job(alpha, upload)["state"] for upload in (first, last)] == ["COMPLETED"] * 2
    for (file, _), upload in zip(chosen, hostile, strict=True):
        job = _job(alpha, upload)
        assert job["state"] == "FAILED", job
        assert job["failure_class"] == file.failure
        message = job["error"]["message"]
        assert message
        assert "Traceback" not in message
        assert ":\\" not in message
    assert _job(alpha, stuck)["failure_class"] == "timeout"
    assert "8 seconds" in _job(alpha, stuck)["error"]["message"]


class _KillsTheWorker:
    """A parser whose document takes the whole worker down, as an out-of-memory kill does."""

    def __init__(self) -> None:
        self._parser = PdfLayoutParser()
        self.kills = 0

    def __getattr__(self, name: str) -> Any:
        return getattr(self._parser, name)

    def parse(self, data: bytes) -> ParsedDocument:
        if b"poison" in data:
            self.kills += 1
            raise SystemExit(137)
        return self._parser.parse(data)


def test_a_document_that_kills_the_worker_is_given_up(
    alpha: Lab, worker: MakeWorker, owner_engine: Engine
) -> None:
    """Nobody is left to record the failure, so the next worker counts it. Without that, one
    file would take down every worker that is started, for ever."""
    poison = _upload(alpha, sample_paper(marker="x") + b"\n% poison")
    other = _upload(alpha, sample_paper(marker="other"))
    parser = _KillsTheWorker()

    for _ in range(12):
        with contextlib.suppress(SystemExit):
            worker(parser, attempts=3).run(drain=True)
        # Time passes: the lease of the dead worker ends, and so does the wait for a retry.
        with owner_engine.begin() as connection:
            waiting = connection.execute(
                text("UPDATE ingestion_jobs SET available_at = now() - interval '1 minute', "
                     "lease_expires_at = lease_expires_at - interval '1 hour' "
                     "WHERE tenant_id = :tenant AND finished_at IS NULL"),
                {"tenant": alpha.tenant_id},
            ).rowcount  # fmt: skip
        if not waiting:
            break
    else:
        pytest.fail("the document still kills workers")

    assert parser.kills == 3
    job = _job(alpha, poison)
    assert job["state"] == "FAILED", job
    assert "the worker stopped" in job["error"]["message"]
    assert _job(alpha, other)["state"] == "COMPLETED"


def _claims_of(lab: Lab, upload: Any) -> list[dict[str, Any]]:
    version = upload["version"]["id"]
    summaries = lab.viewer.get(f"{lab.base}/claims?paper_version_id={version}")["items"]
    return [lab.viewer.get(f"{lab.base}/claims/{claim['id']}") for claim in summaries]


def _obedient(*quotes: str) -> ModelExtractor:
    return ModelExtractor(
        ObedientModel(
            {
                "claims": [
                    {
                        "claim_type": "empirical_finding", "proposition": f"Claim {index}.",
                        "epistemic_status": "author_reported",
                        "quotes": [{"text": quote, "page": 1}],
                    }
                    for index, quote in enumerate(quotes)
                ]
            }
        )
    )  # fmt: skip


def test_hidden_text_is_reported_and_is_no_evidence(alpha: Lab, worker: MakeWorker) -> None:
    upload = _upload(alpha, HIDDEN_TEXT["mode that paints nothing"][1]())
    worker(extractor=_obedient(VISIBLE, SECRET)).run(drain=True)

    outputs = _job(alpha, upload)["stage_outputs"]
    [note] = outputs["hidden_text"]
    assert (note["page"], note["reason"]) == (1, HiddenReason.INVISIBLE)
    assert outputs["hidden_characters"] == note["characters"] > 40

    claims = {claim["proposition"]: claim for claim in _claims_of(alpha, upload)}
    evidence = [link for claim in claims.values() for link in claim["evidence"]]
    assert len(evidence) == 1
    [link] = claims["Claim 0."]["evidence"]
    seen = alpha.viewer.get(f"{alpha.base}/spans/{link['evidence_span_id']}/resolution")
    assert seen["span"]["exact_text"] == VISIBLE
    # Somebody who reads this quotation is told that the page has text that does not show.
    assert seen["notices"] == ["hidden_text_on_page"]


def test_text_over_a_picture_is_evidence_with_a_warning(alpha: Lab, worker: MakeWorker) -> None:
    """A scanned page: the text may differ from what the picture shows, and only a person can
    compare the two."""
    upload = _upload(alpha, scanned_page())
    worker(extractor=_obedient(SECRET)).run(drain=True)

    assert _job(alpha, upload)["stage_outputs"]["pages_with_text_over_images"] == [1]
    [claim] = _claims_of(alpha, upload)
    [link] = claim["evidence"]
    assert "text_over_image" in link["verification_details"]["V1"]["rules"]
    seen = alpha.viewer.get(f"{alpha.base}/spans/{link['evidence_span_id']}/resolution")
    assert seen["notices"] == ["text_over_image"]


def test_an_ordinary_quotation_has_no_notice(alpha: Lab, worker: MakeWorker) -> None:
    upload = _upload(alpha, one_page(VISIBLE))
    worker(extractor=_obedient(VISIBLE)).run(drain=True)
    [claim] = _claims_of(alpha, upload)
    [link] = claim["evidence"]
    seen = alpha.viewer.get(f"{alpha.base}/spans/{link['evidence_span_id']}/resolution")
    assert seen["notices"] == []


@pytest.mark.parametrize("bad", ["a\0b", "a\ud800b"], ids=["NUL", "half a character"])
def test_text_that_cannot_be_stored_is_refused_by_every_door(alpha: Lab, bad: str) -> None:
    """422 and not 500: PostgreSQL refuses NUL, and half a surrogate pair is not UTF-8."""
    api, base = alpha.researcher, alpha.base
    project = api.post(f"{base}/projects", {"name": "P"})
    project_path = f"{base}/projects/{project['id']}"
    paper = alpha.paper()
    version = alpha.version(paper["id"])
    run = alpha.parse_run(version["id"])
    span = {
        "span_kind": "text", "page_start": 1, "page_end": 1, "char_start": 0,
        "char_end": len(bad), "exact_text": bad, "bounding_boxes": [],
    }  # fmt: skip
    for path, body in (
        (f"{base}/projects", {"name": bad}),
        (f"{base}/projects", {"name": "P", "description": bad}),
        (f"{base}/papers", {"title": bad, "publication_type": "preprint"}),
        (f"{base}/parse-runs/{run['id']}/spans", span),
        (f"{project_path}/research-runs", {"question": bad}),
        (f"{project_path}/search", {"query": bad}),
        (f"{project_path}/gap-analyses", {"question": bad}),
    ):
        # As the escapes \\u0000 and \\ud800, which any JSON may have.
        response = api._client.post(
            f"/api/v1{path}",
            content=json.dumps(body),
            headers={**api._headers, "Content-Type": "application/json"},
        )
        assert response.status_code == 422, (path, response.status_code, response.text)
    for path in (f"{base}/entities?q=a%00b", f"{base}/graph/nodes?q=a%00b"):
        assert api.request("GET", path).status_code == 422, path


def test_form_fields_of_an_upload_are_checked_too(alpha: Lab) -> None:
    for form in ({"title": "a\0b"}, {"title": "x" * 1_000}, {"doi": "10.1/a\0b"}):
        assert _upload(alpha, sample_paper(), 422, **form)
    # Refused while the form is read, before it is known which field it is.
    assert _upload(alpha, sample_paper(), 400, title="x" * 100_000)


def test_every_reason_for_hidden_text_reaches_the_job(alpha: Lab, worker: MakeWorker) -> None:
    uploads = {
        name: _upload(alpha, make() + f"\n% {name}".encode()) for name, (_, make) in
        list(HIDDEN_TEXT.items())[::3]
    }  # fmt: skip
    worker().run(drain=True)
    for name, upload in uploads.items():
        outputs = _job(alpha, upload)["stage_outputs"]
        reasons = {note["reason"] for note in outputs["hidden_text"]}
        assert reasons == {HIDDEN_TEXT[name][0]}, name


def test_the_uploaded_name_of_a_file_is_not_used_as_a_path(alpha: Lab, object_root: Path) -> None:
    before = {path for path in object_root.rglob("*") if path.is_file()}
    response = alpha.researcher._client.post(
        f"/api/v1{alpha.base}/uploads",
        files={"file": ("../../evil\u202efdp.exe", sample_paper(marker="n"), "application/pdf")},
        headers=alpha.researcher._headers,
    )
    assert response.status_code == 201, response.text
    created = {path for path in object_root.rglob("*") if path.is_file()} - before
    assert created
    assert all("evil" not in str(path) for path in created)
    assert not list(object_root.parent.glob("evil*"))
