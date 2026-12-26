"""What happens to a paper when something fails while it is being ingested.

For every failure the same three questions: does the person see what is going on, is anything
lost, duplicated or wrongly marked complete, and does the system recover without repair by hand
(docs/operations/failure-modes.md). Outages of real services are in tests/resilience.
"""

import errno
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from app import cli
from app.application.ingestion.pipeline import IngestionPipeline, PipelineSettings
from app.application.ports import Extractor, OutboxMessage
from app.core.config import Settings
from app.domain.common.errors import UnavailableError
from app.domain.documents.parsed import ParsedDocument
from app.domain.extraction.contracts import ExtractionOutcome, ExtractorIdentity
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.extraction.builtin import BuiltinExtractor
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.postgres.failed_events import requeue_failed_events
from app.infrastructure.postgres.monitoring import PostgresMonitor
from app.infrastructure.postgres.repositories.ingestion import PostgresWorkQueue
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.worker import EventHandler, Worker
from tests.integration.conftest import BACKEND_DIR, Lab, TestDatabaseSettings, as_tenant
from tests.support.pdf import sample_paper

INGESTED = "paper_version.ingested"
RECORDS = (
    "claims", "claim_evidence", "source_spans", "entities", "entity_mentions", "experiments",
    "research_questions", "results", "result_evidence", "parse_runs", "document_sections",
    "document_tables", "condition_sets", "conditions",
)  # fmt: skip


# ------------------------------------------------------------------------------ helpers
class Scripted:
    """The rule-based extractor with something happening first."""

    def __init__(self, before: Callable[[], None]) -> None:
        self._before = before
        self.calls = 0

    @property
    def identity(self) -> ExtractorIdentity:
        return BuiltinExtractor().identity

    def extract(self, document: ParsedDocument, *, token_budget: int) -> ExtractionOutcome:
        self.calls += 1
        self._before()
        return BuiltinExtractor().extract(document, token_budget=token_budget)


class BrokenStore(FilesystemBlobStore):
    """A store that fails while ``broken`` is set."""

    broken: bool = False

    def put(self, key: str, data: bytes, media_type: str) -> None:
        if self.broken:
            raise UnavailableError("the file store could not save the file; try again shortly")
        super().put(key, data, media_type)

    def get(self, key: str) -> bytes:
        if self.broken:
            raise UnavailableError("the file store cannot be reached right now; try again shortly")
        return super().get(key)


type MakeWorker = Callable[..., Worker]


@pytest.fixture
def make_worker(app_engine: Engine, object_root: Path) -> MakeWorker:
    def make(
        *,
        name: str = "test-worker",
        extractor: Extractor | None = None,
        store: FilesystemBlobStore | None = None,
        handlers: Mapping[str, EventHandler] | None = None,
        lease_seconds: int = 300,
        max_attempts: int = 3,
        max_event_attempts: int = 8,
        outage_poll_seconds: float = 30.0,
        indexing_poll_seconds: float = 0,
        pipeline_type: type[IngestionPipeline] = IngestionPipeline,
    ) -> Worker:
        files = store or FilesystemBlobStore(object_root)
        pipeline = pipeline_type(
            PostgresUnitOfWorkFactory(app_engine),
            lambda tenant_id: TenantScopedStore(files, tenant_id),
            PdfLayoutParser(),
            extractor or BuiltinExtractor(),
            None,
            PipelineSettings(
                max_attempts=max_attempts,
                lease_seconds=lease_seconds,
                indexing_poll_seconds=indexing_poll_seconds,
                outage_poll_seconds=outage_poll_seconds,
            ),
        )
        return Worker(
            PostgresWorkQueue(app_engine), pipeline, worker_id=name,
            lease_seconds=lease_seconds, poll_seconds=0.01, handlers=handlers,
            max_event_attempts=max_event_attempts,
        )  # fmt: skip

    return make


def _upload(lab: Lab) -> Any:
    return lab.researcher.upload(f"{lab.base}/uploads", sample_paper(marker=uuid4().hex))


def _job(lab: Lab, upload: Mapping[str, Any]) -> dict[str, Any]:
    path = f"{lab.base}/ingestion-jobs/{upload['job']['id']}"
    return lab.viewer.get(path)  # type: ignore[no-any-return]


def _counts(engine: Engine, lab: Lab) -> dict[str, int]:
    with engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        return {
            table: connection.execute(text(f"SELECT count(*) FROM {table}")).scalar_one()  # noqa: S608
            for table in RECORDS
        }


def _runs(lab: Lab, upload: Mapping[str, Any]) -> list[str]:
    path = f"{lab.base}/paper-versions/{upload['version']['id']}/extraction-runs"
    return sorted(run["status"] for run in lab.viewer.get(path)["items"])


def _outbox(engine: Engine, lab: Lab, event_type: str = INGESTED) -> list[Any]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT id, attempts, processed_at, failed_at, last_error, lease_owner "
                    "FROM outbox_events WHERE tenant_id = :tenant AND event_type = :type "
                    "ORDER BY created_at, id"
                ),
                {"tenant": lab.tenant_id, "type": event_type},
            )
        )


def _time_passes(engine: Engine, lab: Lab, *, leases: bool = False) -> None:
    """Every wait of this tenant's work is over; with ``leases``, its leases have run out too."""
    with engine.begin() as connection:
        for table in ("ingestion_jobs", "outbox_events"):
            connection.execute(
                text(
                    f"UPDATE {table} SET available_at = now() - interval '1 second' "  # noqa: S608
                    "WHERE tenant_id = :tenant AND available_at > now()"
                ),
                {"tenant": lab.tenant_id},
            )
            if leases:
                connection.execute(
                    text(
                        f"UPDATE {table} SET lease_expires_at = now() - interval '1 second' "  # noqa: S608
                        "WHERE tenant_id = :tenant AND lease_expires_at IS NOT NULL"
                    ),
                    {"tenant": lab.tenant_id},
                )


@pytest.fixture
def expected(alpha: Lab, beta: Lab, make_worker: MakeWorker, app_engine: Engine) -> dict[str, int]:
    """The records one undisturbed ingestion of the sample paper writes, from another tenant."""
    _upload(beta)
    make_worker().run(drain=True)
    counts = _counts(app_engine, beta)
    assert counts["claims"] == 5
    return counts


# ------------------------------------------------------------------ a worker that is killed
@pytest.mark.parametrize(
    "stage",
    ["UPLOADED", "VALIDATING", "PARSING", "EXTRACTING", "VERIFYING", "PERSISTING", "INDEXING"],
)
def test_a_worker_killed_in_the_middle_of_a_stage_loses_and_duplicates_nothing(
    stage: str,
    alpha: Lab,
    expected: dict[str, int],
    make_worker: MakeWorker,
    test_database: TestDatabaseSettings,
    app_engine: Engine,
    owner_engine: Engine,
    object_root: Path,
) -> None:
    upload = _upload(alpha)
    assert test_database.app_database_url is not None
    name = f"killed-{uuid4().hex[:8]}"
    victim = subprocess.Popen(  # noqa: S603 - this interpreter, fixed arguments
        [
            sys.executable, "-m", "tests.support.stalled_worker", test_database.app_database_url,
            str(object_root), name, upload["job"]["id"], stage,
        ],
        cwd=BACKEND_DIR, stdout=subprocess.PIPE, text=True,
    )  # fmt: skip
    try:
        assert victim.stdout is not None
        assert any(line.strip() == "stalled" for line in victim.stdout), "it ended by itself"
    finally:
        victim.kill()
        victim.wait(timeout=30)

    # Not marked further than it got, and still held by the dead worker.
    interrupted = _job(alpha, upload)
    assert interrupted["state"] == stage
    make_worker(name="other").run(drain=True)
    assert _job(alpha, upload)["state"] == stage

    # Once the lease has run out, another worker finishes the job. Nobody has to do anything. The
    # file may be what killed the first worker, so this counts as an attempt, and the next one
    # comes a little later.
    for _ in range(2):
        _time_passes(owner_engine, alpha, leases=True)
        make_worker(name="other").run(drain=True)
    done = _job(alpha, upload)
    assert done["state"] == "COMPLETED", done
    # Before the first stage no worker has touched the file.
    assert done["attempt_count"] == (0 if stage == "UPLOADED" else 1)
    assert _counts(app_engine, alpha) == expected
    assert len(_outbox(owner_engine, alpha)) == 1
    # The extraction of the dead worker is not shown as running for ever.
    assert _runs(alpha, upload) in (["succeeded"], ["failed", "succeeded"])


def test_a_worker_that_comes_back_under_its_name_goes_on_at_once(
    alpha: Lab, make_worker: MakeWorker, app_engine: Engine
) -> None:
    """A container that was killed restarts with the same host name and process id."""
    upload = _upload(alpha)
    queue = PostgresWorkQueue(app_engine)
    while (claimed := queue.claim_job("container-1:1", 3600)) is not None:
        if str(claimed.job_id) == upload["job"]["id"]:
            break
    assert claimed is not None

    make_worker(name="another:1").run(drain=True)
    assert _job(alpha, upload)["state"] == "UPLOADED"
    make_worker(name="container-1:1").run(drain=True)
    assert _job(alpha, upload)["state"] == "COMPLETED"


@pytest.mark.parametrize("interrupted", [True, False])
def test_a_worker_that_was_killed_uses_an_attempt_and_one_that_lost_the_database_does_not(
    interrupted: bool,
    alpha: Lab,
    make_worker: MakeWorker,
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    """Both leave the job in the middle of a stage. Only the worker itself knows which it was."""
    upload = _upload(alpha)

    def gone() -> None:
        raise UnavailableError("the database cannot be reached right now")

    class Lost(IngestionPipeline):
        """The database is gone, so the pause cannot be saved either."""

        def _pause(self, job: Any, outage: UnavailableError) -> Any:
            raise outage

    worker = make_worker(name="first", extractor=Scripted(gone), pipeline_type=Lost)
    with pytest.raises(UnavailableError):
        worker.run(drain=True)
    assert _job(alpha, upload)["state"] == "EXTRACTING"

    PostgresWorkQueue(app_engine).release("first", interrupted=interrupted)
    make_worker(name="first").run(drain=True)
    after = _job(alpha, upload)
    if interrupted:
        assert (after["state"], after["attempt_count"]) == ("RETRY_PENDING", 1)
        _time_passes(owner_engine, alpha)
        make_worker(name="first").run(drain=True)
    assert _job(alpha, upload)["state"] == "COMPLETED"
    assert _job(alpha, upload)["attempt_count"] == int(interrupted)


# ------------------------------------------------------------------------ leases and races
def test_two_workers_never_get_the_same_job(
    alpha: Lab, beta: Lab, make_worker: MakeWorker, app_engine: Engine, owner_engine: Engine
) -> None:
    make_worker().run(drain=True)  # nothing of other tests is left
    uploads = [_upload(lab) for lab in (alpha, beta) for _ in range(4)]
    queue = PostgresWorkQueue(app_engine)
    start = threading.Barrier(8)

    def claim_all(number: int) -> list[UUID]:
        start.wait()
        claimed = []
        while (job := queue.claim_job(f"racer-{number}", 300)) is not None:
            claimed.append(job.job_id)
        return claimed

    with ThreadPoolExecutor(8) as pool:
        claimed = [job for jobs in pool.map(claim_all, range(8)) for job in jobs]
    assert sorted(claimed) == sorted(UUID(upload["job"]["id"]) for upload in uploads)

    # And with whole workers racing for the same work, every paper is there once.
    for number in range(8):
        queue.release(f"racer-{number}")
    workers = [make_worker(name=f"worker-{number}") for number in range(3)]
    with ThreadPoolExecutor(3) as pool:
        list(pool.map(lambda worker: worker.run(drain=True), workers))
    for lab in (alpha, beta):
        _time_passes(owner_engine, lab)
    make_worker().run(drain=True)
    states = [_job(lab, upload)["state"] for lab, upload in zip(
        [alpha] * 4 + [beta] * 4, uploads, strict=True)]  # fmt: skip
    assert states == ["COMPLETED"] * 8
    for lab in (alpha, beta):
        assert _counts(app_engine, lab)["claims"] == 5 * 4
        assert len(_outbox(owner_engine, lab)) == 4


def test_a_worker_whose_lease_ran_out_cannot_overwrite_the_one_that_took_over(
    alpha: Lab,
    expected: dict[str, int],
    make_worker: MakeWorker,
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    upload = _upload(alpha)

    def taken_over() -> None:
        # The slow worker is still inside this stage when its lease runs out.
        # The second one cannot know that the first still works, so it counts an attempt.
        for _ in range(2):
            _time_passes(owner_engine, alpha, leases=True)
            make_worker(name="second").run(drain=True)
        assert _job(alpha, upload)["state"] == "COMPLETED"

    slow = Scripted(taken_over)
    make_worker(name="first", extractor=slow).run(drain=True)
    assert slow.calls == 1

    done = _job(alpha, upload)
    assert (done["state"], done["attempt_count"]) == ("COMPLETED", 1)
    assert _counts(app_engine, alpha) == expected
    assert _runs(alpha, upload) == ["failed", "succeeded"]
    assert len(_outbox(owner_engine, alpha)) == 1


def test_a_slow_stage_keeps_its_job_by_renewing_the_lease(
    alpha: Lab, make_worker: MakeWorker, app_engine: Engine
) -> None:
    upload = _upload(alpha)
    stolen: list[UUID] = []

    def slower_than_the_lease() -> None:
        thief = PostgresWorkQueue(app_engine)
        end = time.monotonic() + 5
        while time.monotonic() < end:
            job = thief.claim_job("thief", 300)
            if job is not None:
                stolen.append(job.job_id)
            time.sleep(0.2)

    make_worker(extractor=Scripted(slower_than_the_lease), lease_seconds=2).run(drain=True)
    assert UUID(upload["job"]["id"]) not in stolen
    assert _job(alpha, upload)["state"] == "COMPLETED"
    PostgresWorkQueue(app_engine).release("thief")


# ------------------------------------------------------------------------------- stopping
def test_a_finished_job_is_held_by_nobody(
    alpha: Lab, make_worker: MakeWorker, owner_engine: Engine
) -> None:
    """Otherwise the count of jobs in work, which an operator looks at before stopping a worker,
    grows with every paper."""
    upload = _upload(alpha)
    make_worker().run(drain=True)
    assert _job(alpha, upload)["state"] == "COMPLETED"
    with owner_engine.connect() as connection:
        row = connection.execute(
            text("SELECT lease_owner, lease_expires_at FROM ingestion_jobs WHERE id = :id"),
            {"id": upload["job"]["id"]},
        ).one()
    assert tuple(row) == (None, None)


def test_a_worker_asked_to_stop_finishes_its_stage_and_hands_the_job_back(
    alpha: Lab,
    expected: dict[str, int],
    make_worker: MakeWorker,
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    upload = _upload(alpha)
    stopping: list[Worker] = []
    extractor = Scripted(lambda: stopping[0].stop())
    worker = make_worker(name="stopping", extractor=extractor)
    stopping.append(worker)
    worker.run()  # returns because it was stopped, not because the work was done

    handed_back = _job(alpha, upload)
    assert handed_back["state"] == "VERIFYING"  # the extraction it was in is kept
    assert (handed_back["attempt_count"], handed_back["error"]) == (0, None)
    with owner_engine.connect() as connection:
        leases = connection.execute(
            text("SELECT count(*) FROM ingestion_jobs WHERE lease_owner = 'stopping'")
        ).scalar_one()
        events = connection.execute(
            text("SELECT count(*) FROM outbox_events WHERE lease_owner = 'stopping'")
        ).scalar_one()
    assert (leases, events) == (0, 0)

    make_worker(name="next").run(drain=True)
    assert _job(alpha, upload)["state"] == "COMPLETED"
    assert extractor.calls == 1
    assert _runs(alpha, upload) == ["succeeded"]
    assert _counts(app_engine, alpha) == expected


# ------------------------------------------------------------------------ the file store
def test_a_job_waits_for_the_file_store_without_using_an_attempt(
    alpha: Lab,
    expected: dict[str, int],
    make_worker: MakeWorker,
    app_engine: Engine,
    owner_engine: Engine,
    object_root: Path,
) -> None:
    upload = _upload(alpha)
    store = BrokenStore(object_root)

    def breaks() -> None:
        store.broken = True

    worker = make_worker(store=store, extractor=Scripted(breaks))
    worker.run(drain=True)
    # Far longer than any number of attempts would last.
    for _ in range(6):
        waiting = _job(alpha, upload)
        assert waiting["state"] == "EXTRACTING"
        assert waiting["attempt_count"] == 0
        assert waiting["error"]["waiting"] is True
        assert "file store" in waiting["error"]["message"]
        _time_passes(owner_engine, alpha)
        worker.run(drain=True)

    store.broken = False
    _time_passes(owner_engine, alpha)
    make_worker(store=store).run(drain=True)
    done = _job(alpha, upload)
    assert (done["state"], done["attempt_count"], done["error"]) == ("COMPLETED", 0, None)
    assert "running" not in _runs(alpha, upload)
    assert _counts(app_engine, alpha) == expected


def test_a_full_disk_refuses_an_upload_cleanly_and_leaves_nothing_behind(
    alpha: Lab, object_root: Path, monkeypatch: pytest.MonkeyPatch, owner_engine: Engine
) -> None:
    written = Path.write_bytes

    def full(path: Path, data: bytes) -> int:
        written(path, data[:100])  # some of it fits
        raise OSError(errno.ENOSPC, "No space left on device", str(path))

    monkeypatch.setattr(Path, "write_bytes", full)
    data = sample_paper(marker=uuid4().hex)
    refused = alpha.researcher.upload(f"{alpha.base}/uploads", data, expected=503)
    assert refused["code"] == "dependency_unavailable"
    assert str(object_root) not in refused["detail"]
    assert "No space" not in refused["detail"]
    monkeypatch.undo()

    assert alpha.viewer.get(f"{alpha.base}/ingestion-jobs")["items"] == []
    assert alpha.viewer.get(f"{alpha.base}/papers")["items"] == []
    tenant_files = object_root / "tenants" / str(alpha.tenant_id)
    assert [path for path in tenant_files.rglob("*") if path.is_file()] == []
    # The same file is accepted once there is room again.
    alpha.researcher.upload(f"{alpha.base}/uploads", data)


# ------------------------------------------------------------------------ model providers
@pytest.mark.parametrize(
    ("failure_class", "message"),
    [
        (FailureClass.TIMEOUT, "the model provider timed out"),
        (FailureClass.PROVIDER_ERROR, "the provider's rate limit or quota was reached (429)"),
        (FailureClass.PROVIDER_ERROR, "the model provider sent an answer that cannot be read"),
    ],
)
def test_a_provider_that_fails_for_a_while_is_tried_again_by_itself(
    failure_class: FailureClass,
    message: str,
    alpha: Lab,
    expected: dict[str, int],
    make_worker: MakeWorker,
    app_engine: Engine,
    owner_engine: Engine,
) -> None:
    upload = _upload(alpha)
    failing = [True]

    def provider() -> None:
        if failing[0]:
            raise IngestionFailure(failure_class, message)

    worker = make_worker(extractor=Scripted(provider))
    worker.run(drain=True)
    waiting = _job(alpha, upload)
    assert (waiting["state"], waiting["attempt_count"]) == ("RETRY_PENDING", 1)
    assert waiting["failed_stage"] == "EXTRACTING"
    assert waiting["error"]["message"] == message
    assert _runs(alpha, upload) == ["failed"]

    failing[0] = False
    _time_passes(owner_engine, alpha)
    worker.run(drain=True)
    assert _job(alpha, upload)["state"] == "COMPLETED"
    assert _runs(alpha, upload) == ["failed", "succeeded"]
    assert _counts(app_engine, alpha) == expected


def test_a_defect_in_the_extraction_does_not_leave_a_run_running(
    alpha: Lab, make_worker: MakeWorker
) -> None:
    upload = _upload(alpha)

    def defect() -> None:
        raise ZeroDivisionError("secret detail")

    make_worker(extractor=Scripted(defect), max_attempts=1).run(drain=True)
    failed = _job(alpha, upload)
    assert (failed["state"], failed["failure_class"]) == ("FAILED", "internal_error")
    assert "secret detail" not in str(failed["error"])
    assert _runs(alpha, upload) == ["failed"]


# ------------------------------------------------------------------------------ the outbox
def test_a_poison_event_is_given_up_and_does_not_block_the_others(
    alpha: Lab,
    beta: Lab,
    make_worker: MakeWorker,
    owner_engine: Engine,
    test_database: TestDatabaseSettings,
    capsys: pytest.CaptureFixture[str],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    poisoned = _upload(alpha)
    healthy = _upload(beta)
    fixed = [False]
    delivered: list[UUID] = []

    def handler(event: OutboxMessage) -> None:
        if event.tenant_id == alpha.tenant_id and not fixed[0]:
            raise RuntimeError("this record breaks the projection")
        delivered.append(event.tenant_id)

    worker = make_worker(
        handlers={INGESTED: handler}, max_event_attempts=4, indexing_poll_seconds=30
    )
    worker.run(drain=True)
    for lab in (alpha, beta):
        _time_passes(owner_engine, lab)
    worker.run(drain=True)
    # The other tenant's paper is not held up.
    assert _job(beta, healthy)["state"] == "COMPLETED"
    held = _job(alpha, poisoned)
    assert held["state"] == "INDEXING"
    assert held["error"]["waiting"] is True

    for _ in range(12):
        _time_passes(owner_engine, alpha)
        worker.run(drain=True)
    [event] = _outbox(owner_engine, alpha)
    assert (event.attempts, event.processed_at) == (4, None)
    assert event.failed_at is not None

    # The person sees a failed job with a reason, not one that is indexing for ever, and it is
    # not marked complete.
    failed = _job(alpha, poisoned)
    assert (failed["state"], failed["failed_stage"]) == ("FAILED", "INDEXING")
    assert "search index" in failed["error"]["message"]
    assert "breaks the projection" not in str(failed["error"])

    # It ages no backlog any more, and the metrics count it apart from what is still tried.
    counted = {
        count.queue: count.waiting
        for count in PostgresMonitor(str(test_database.app_database_url)).queues()
        if count.label == INGESTED
    }
    assert counted == {"outbox_events_given_up": 1}

    # An operator can list what was given up.
    assert test_database.database_url is not None
    settings = Settings(
        _env_file=None, environment="test", migration_database_url=test_database.database_url
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    assert cli.main(["failed-events"]) == 0
    listed = capsys.readouterr().out
    assert str(event.id) in listed
    assert "RuntimeError" in listed
    # The message of an exception can repeat a paper's text; this list spans all tenants.
    assert "breaks the projection" not in listed

    # Once the defect is fixed, a retry by the person delivers the event.
    fixed[0] = True
    alpha.researcher.post(
        f"{alpha.base}/ingestion-jobs/{poisoned['job']['id']}/retry", None, expected=200
    )
    worker.run(drain=True)
    assert _job(alpha, poisoned)["state"] == "COMPLETED"
    assert delivered.count(alpha.tenant_id) == 1
    [event] = _outbox(owner_engine, alpha)
    assert (event.failed_at, event.last_error) == (None, None)
    assert event.processed_at is not None


def test_events_after_a_given_up_one_are_delivered(
    alpha: Lab, app_engine: Engine, owner_engine: Engine
) -> None:
    queue = PostgresWorkQueue(app_engine)
    claim = alpha.accepted_claim()  # several events of one aggregate, delivered in order

    def mine() -> list[OutboxMessage]:
        events = queue.claim_events("relay", 200, 60)
        for event in events:
            if event.aggregate_id != UUID(claim["id"]):
                queue.complete_event(event.id, "relay", None)
        return [event for event in events if event.aggregate_id == UUID(claim["id"])]

    [first] = mine()
    assert first.event_type == "claim.created"
    assert not queue.fail_event(first.id, "relay", "broken", transient=False, max_attempts=2)
    _time_passes(owner_engine, alpha)
    [again] = mine()
    assert again.id == first.id
    assert queue.fail_event(first.id, "relay", "broken", transient=False, max_attempts=2)

    _time_passes(owner_engine, alpha)
    [second] = mine()
    assert second.id != first.id

    # The operator queues it again.
    with owner_engine.begin() as connection:
        connection.execute(
            text("SELECT complete_outbox_event(:id, 'relay', NULL)"), {"id": second.id}
        )
    assert requeue_failed_events(owner_engine, first.id) == 1
    assert first.id in [event.id for event in mine()]
    queue.release("relay")


def test_an_outage_of_any_length_never_gives_an_event_up(
    alpha: Lab, make_worker: MakeWorker, owner_engine: Engine
) -> None:
    upload = _upload(alpha)
    down = [True]

    def handler(event: OutboxMessage) -> None:
        if down[0]:
            raise UnavailableError("the search index cannot be reached")

    worker = make_worker(
        handlers={INGESTED: handler}, max_event_attempts=2, indexing_poll_seconds=30
    )
    for _ in range(5):
        worker.run(drain=True)
        _time_passes(owner_engine, alpha)
    waiting = _job(alpha, upload)
    assert (waiting["state"], waiting["attempt_count"]) == ("INDEXING", 0)
    [event] = _outbox(owner_engine, alpha)
    assert (event.attempts, event.failed_at) == (0, None)

    down[0] = False
    for _ in range(2):
        worker.run(drain=True)
        _time_passes(owner_engine, alpha)
    assert _job(alpha, upload)["state"] == "COMPLETED"


# ------------------------------------------------------------------------------ the worker
class FailingQueue(PostgresWorkQueue):
    """A queue whose database is away for the first few calls."""

    def __init__(self, engine: Engine, failures: int) -> None:
        super().__init__(engine)
        self.failures = failures

    def claim_events(self, worker_id: str, limit: int, lease_seconds: int) -> list[OutboxMessage]:
        if self.failures:
            self.failures -= 1
            raise UnavailableError("the database cannot be reached right now")
        return super().claim_events(worker_id, limit, lease_seconds)


def test_a_worker_outlives_a_database_outage(
    alpha: Lab, make_worker: MakeWorker, app_engine: Engine
) -> None:
    upload = _upload(alpha)
    worker = make_worker()
    queue = FailingQueue(app_engine, failures=3)
    worker._queue = queue
    thread = threading.Thread(target=worker.run, daemon=True)
    thread.start()
    try:
        end = time.monotonic() + 60
        while _job(alpha, upload)["state"] != "COMPLETED" and time.monotonic() < end:
            time.sleep(0.2)
    finally:
        worker.stop()
        thread.join(timeout=30)
    assert queue.failures == 0
    assert _job(alpha, upload)["state"] == "COMPLETED"
    assert not thread.is_alive()


def test_a_draining_worker_reports_an_outage_to_its_caller(
    make_worker: MakeWorker, app_engine: Engine
) -> None:
    worker = make_worker()
    worker._queue = FailingQueue(app_engine, failures=1)
    with pytest.raises(UnavailableError):
        worker.run(drain=True)


def test_only_the_runtime_role_may_call_the_functions_that_cross_tenants(
    owner_engine: Engine, app_engine: Engine
) -> None:
    """They run with the owner's rights, so row-level security does not stop them. PostgreSQL lets
    everybody call a new function unless that is taken away."""
    signatures = (
        "extend_job_lease(uuid, text, integer)",
        "release_worker_leases(text, boolean)",
        "fail_outbox_event(uuid, text, text, boolean, integer)",
    )
    with owner_engine.connect() as connection:
        for signature in signatures:
            allowed = set(
                connection.execute(
                    text(
                        "SELECT CASE WHEN a.grantee = 0 THEN 'everybody' "
                        "ELSE pg_get_userbyid(a.grantee)::text END "
                        "FROM pg_proc p, aclexplode(p.proacl) a "
                        "WHERE p.oid = CAST(:signature AS regprocedure)"
                    ),
                    {"signature": signature},
                ).scalars()
            )
            assert allowed == {owner_engine.url.username, app_engine.url.username}, signature
