"""One service at a time goes away and comes back (docs/operations/failure-modes.md).

For each: what a person sees meanwhile, that nothing is lost or wrongly marked complete, and that
the same API process and the same worker go on by themselves when the service is back.
"""

import time
from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from typing import Any
from uuid import uuid4

import pytest
from httpx2 import Response

from app.domain.common.errors import NotFoundError, UnavailableError
from app.infrastructure.storage.s3 import S3BlobStore
from tests.integration.conftest import Lab
from tests.resilience.conftest import (
    Installation,
    object_storage,
    s3_settings,
    temporary_disk,
)
from tests.support.containers import Service, until
from tests.support.pdf import sample_paper

INTERNALS = ("127.0.0.1", "research_app", "research_owner", "psycopg", "Traceback", "SELECT",
             "botocore", "qdrant", "tenants/")  # fmt: skip


def _upload(lab: Lab, expected: int = 201) -> Any:
    data = sample_paper(marker=uuid4().hex)
    return lab.researcher.upload(f"{lab.base}/uploads", data, expected=expected)


def _job(lab: Lab, upload: Any) -> dict[str, Any]:
    path = f"{lab.base}/ingestion-jobs/{upload['job']['id']}"
    return lab.viewer.get(path)  # type: ignore[no-any-return]


def _project(lab: Lab, upload: Any) -> str:
    project = lab.researcher.post(f"{lab.base}/projects", {"name": "Video prediction"})
    path = f"{lab.base}/projects/{project['id']}"
    lab.researcher.put(f"{path}/papers/{upload['paper_id']}")
    return path


def _claims(lab: Lab) -> int:
    return len(lab.viewer.get(f"{lab.base}/claims?limit=200")["items"])


def _timed(call: Any) -> tuple[Any, float]:
    since = time.monotonic()
    result = call()
    return result, time.monotonic() - since


def _assert_clean_outage(response: Response) -> None:
    """A problem document that says to try again and nothing about the inside."""
    assert response.status_code == 503, response.text
    assert response.headers["content-type"] == "application/problem+json"
    problem = response.json()
    assert problem["code"] == "dependency_unavailable"
    assert "try again" in problem["detail"]
    for internal in INTERNALS:
        assert internal not in response.text


def _assert_health(installation: Installation, down: str, *, ready: bool = False) -> None:
    """Alive at once, and within seconds not ready, naming what is missing. Without object
    storage (``ready``) requests still go to the process: most of them do not need a file."""
    health, seconds = _timed(lambda: installation.client.get("/api/v1/health"))
    assert (health.status_code, health.json()["status"]) == (200, "ok")
    assert seconds < 1
    readiness, seconds = _timed(lambda: installation.client.get("/api/v1/health/ready"))
    assert readiness.status_code == (200 if ready else 503)
    assert seconds < 5
    checks = readiness.json()["checks"]
    assert checks.pop(down) == "unavailable"
    assert set(checks.values()) == {"ok"}


@pytest.fixture
def back(installation: Installation) -> Iterator[None]:
    """Whatever a test did, the next one starts with every service running."""
    yield
    for service in (installation.postgres, installation.qdrant, installation.objects):
        if service.run("true").returncode != 0:
            service.start()
    until("every service is back", lambda: set(installation.ready().values()) == {"ok"})


# ---------------------------------------------------------------------------- PostgreSQL
def test_the_database_goes_away_and_comes_back(
    installation: Installation, lab: Lab, back: None
) -> None:
    before = _upload(lab)
    worker = installation.start_worker()
    until("the worker has begun", lambda: _job(lab, before)["state"] != "UPLOADED")
    waiting = [_upload(lab) for _ in range(2)]

    installation.postgres.kill()
    _assert_health(installation, "database")
    papers, seconds = _timed(lambda: lab.viewer.request("GET", f"{lab.base}/papers"))
    _assert_clean_outage(papers)
    assert seconds < 15
    refused = _upload(lab, expected=503)
    assert refused["code"] == "dependency_unavailable"
    time.sleep(3)
    assert worker.is_alive(), "the worker must outlive the outage"

    installation.postgres.start()
    until("the API is ready", lambda: installation.ready()["database"] == "ok", 90)
    # Every connection of the pool heals, not only the first one that is used.
    with ThreadPoolExecutor(12) as pool:
        answers = list(
            pool.map(lambda _: lab.viewer.request("GET", f"{lab.base}/papers"), range(24))
        )
    assert {answer.status_code for answer in answers} == {200}

    uploads = [before, *waiting]
    until(
        "the same worker finishes every paper",
        lambda: all(_job(lab, upload)["state"] == "COMPLETED" for upload in uploads),
    )
    assert worker.is_alive()
    assert [_job(lab, upload)["attempt_count"] for upload in uploads] == [0, 0, 0]
    # Every paper is there once, and the refused one not at all.
    assert _claims(lab) == 5 * 3
    assert len(lab.viewer.get(f"{lab.base}/papers")["items"]) == 3


def test_a_database_that_hangs_does_not_hang_the_health_checks(
    installation: Installation, back: None
) -> None:
    """It accepts connections and never answers, as behind a broken disk."""
    installation.postgres.freeze()
    try:
        # The answer from before may be given again for a second.
        until("the outage is noticed", lambda: installation.ready()["database"] != "ok", 6)
        for _ in range(4):
            _assert_health(installation, "database")
    finally:
        installation.postgres.thaw()
    until("the API is ready", lambda: installation.ready()["database"] == "ok", 30)


# -------------------------------------------------------------------------------- Qdrant
def test_the_search_index_goes_away_and_comes_back(
    installation: Installation, lab: Lab, back: None
) -> None:
    indexed = _upload(lab)
    installation.start_worker()
    until("the first paper is indexed", lambda: _job(lab, indexed)["state"] == "COMPLETED")
    project = _project(lab, indexed)
    query = {"query": "What FVD does WorldSim reach?"}
    assert lab.viewer.post(f"{project}/search", query, 200)["hits"]

    installation.qdrant.kill()
    _assert_health(installation, "search_index")
    _assert_clean_outage(lab.viewer.request("POST", f"{project}/search", query))
    # Everything that does not search goes on, uploads included.
    assert lab.viewer.get(f"{lab.base}/papers")["items"]
    upload = _upload(lab)
    until("the paper waits for the index", lambda: _job(lab, upload)["state"] == "INDEXING")
    until("and says why", lambda: _job(lab, upload)["error"] is not None, 60)
    held = _job(lab, upload)
    assert (held["state"], held["attempt_count"]) == ("INDEXING", 0)
    assert held["error"]["waiting"] is True

    installation.qdrant.start()
    until("the index is ready", lambda: installation.ready()["search_index"] == "ok")
    until("the paper is finished", lambda: _job(lab, upload)["state"] == "COMPLETED")
    lab.researcher.put(f"{project}/papers/{upload['paper_id']}")
    found = lab.viewer.post(f"{project}/search", {**query, "top_k": 50}, 200)["hits"]
    assert {hit["paper_id"] for hit in found} == {indexed["paper_id"], upload["paper_id"]}


# -------------------------------------------------------------------------- object storage
def test_the_object_storage_goes_away_and_comes_back(
    installation: Installation, lab: Lab, back: None
) -> None:
    started = _upload(lab)
    installation.objects.kill()
    _assert_health(installation, "object_storage", ready=True)
    refused = _upload(lab, expected=503)
    assert refused["code"] == "dependency_unavailable"
    content = lab.viewer.request(
        "GET", f"{lab.base}/assets/{started['version']['primary_asset']['id']}/content"
    )
    _assert_clean_outage(content)
    assert len(lab.viewer.get(f"{lab.base}/papers")["items"]) == 1

    installation.start_worker()
    until("the job says why it waits", lambda: _job(lab, started)["error"] is not None)
    held = _job(lab, started)
    assert held["error"]["waiting"] is True
    assert held["attempt_count"] == 0
    assert held["state"] not in {"FAILED", "RETRY_PENDING", "COMPLETED"}

    installation.objects.start()
    until("the store is ready", lambda: installation.ready()["object_storage"] == "ok")
    until("the paper is finished", lambda: _job(lab, started)["state"] == "COMPLETED")
    assert _job(lab, started)["attempt_count"] == 0
    assert _claims(lab) == 5


def test_a_full_object_storage_refuses_writes_and_keeps_what_it_has() -> None:
    store: Service = object_storage(*temporary_disk("48m"))
    try:
        values = s3_settings(store)
        blobs = S3BlobStore(
            bucket="papers", endpoint_url=values["s3_endpoint_url"],
            access_key=values["s3_access_key"], secret_key=values["s3_secret_key"],
            create_bucket=True,
        )  # fmt: skip
        until("the store starts", blobs.reachable)
        block = b"x" * 5_000_000
        prefix = f"tenants/{uuid4()}"
        kept: list[str] = []

        def fill() -> None:
            for number in range(20):
                key = f"{prefix}/{number}.pdf"
                blobs.put(key, block, "application/pdf")
                kept.append(key)

        with pytest.raises(UnavailableError, match="could not save the file"):
            fill()
        assert kept
        for key in kept:
            assert blobs.get(key) == block
        # The write that failed did not leave a part of a file behind.
        with pytest.raises(NotFoundError):
            blobs.get(f"{prefix}/{len(kept)}.pdf")
    finally:
        store.remove()
