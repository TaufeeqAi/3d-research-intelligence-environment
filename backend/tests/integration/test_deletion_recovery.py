"""A deletion that is interrupted finishes later and leaves nothing behind (ADR-031).

The worker is given stores that fail on purpose: one that is unavailable for a while, and a
process that dies. Dying is tried at every single call the worker makes, before the call and
after it took effect, because the interesting moments are the ones nobody thought of.
"""

import itertools
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.application.lifecycle.ports import DeletionLedger, IndexPurge, ObjectStore
from app.application.lifecycle.runner import DeletionRunner, RunnerSettings
from app.application.ports import Embedder, UnitOfWork, UnitOfWorkFactory
from app.application.retrieval.indexing import IndexingService
from app.domain.common.errors import UnavailableError
from app.domain.lifecycle.models import DeletionRequest
from app.domain.retrieval.lexical import Bm25Encoder
from app.domain.retrieval.models import EmbedderIdentity, IndexPoint, IndexScope
from app.domain.vocabulary import ChunkType, DeletionState, DeletionStep
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.retrieval.embedding import HashingEmbedder
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.infrastructure.storage.ledger import StoredDeletionLedger
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab
from tests.integration.lifecycle_lab import lifecycle_client, rows_of, work
from tests.integration.test_retrieval import run_worker
from tests.support.pdf import sample_paper


class Crash(BaseException):
    """The process is killed: nothing that handles errors gets to run."""


@dataclass
class Faults:
    """Sees every call the worker makes to the outside and can make one of them fail."""

    crash_at: int | None = None
    # Raise for calls with this name, as long as it is set.
    unavailable: str | None = None
    # Run something at a call with this name, once.
    during: dict[str, Callable[[], None]] = field(default_factory=dict)
    seen: list[str] = field(default_factory=list)

    def pass_by(self, moment: str) -> None:
        self.seen.append(moment)
        if self.crash_at is not None and len(self.seen) == self.crash_at:
            raise Crash(moment)

    def call(self, name: str, action: Callable[..., Any], *args: Any) -> Any:
        self.pass_by(f"before {name}")
        if name == self.unavailable:
            raise UnavailableError("it does not answer")
        if name in self.during:
            self.during.pop(name)()
        result = action(*args)
        self.pass_by(f"after {name}")
        return result


class Watched:
    """A port whose calls go through the faults."""

    def __init__(self, port: object, name: str, faults: Faults) -> None:
        self._port, self._name, self._faults = port, name, faults

    def __getattr__(self, method: str) -> Callable[..., Any]:
        action = getattr(self._port, method)
        return lambda *args: self._faults.call(f"{self._name}.{method}", action, *args)


class WatchedUnits:
    def __init__(self, units: UnitOfWorkFactory, faults: Faults) -> None:
        self._units, self._faults = units, faults

    @contextmanager
    def begin(self, tenant_id: UUID) -> Iterator[UnitOfWork]:
        self._faults.pass_by("before transaction")
        with self._units.begin(tenant_id) as uow:
            yield uow
        self._faults.pass_by("after transaction")


@dataclass(frozen=True)
class Rig:
    """The real stores, and workers that see them through faults."""

    client: TestClient
    owner_engine: Engine
    units: PostgresUnitOfWorkFactory
    objects: FilesystemBlobStore
    lab: Lab

    @property
    def index(self) -> Any:
        return self.client.app.state.search_index  # type: ignore[attr-defined]

    @property
    def ledger(self) -> StoredDeletionLedger:
        return StoredDeletionLedger(self.objects)

    def runner(self, faults: Faults, **settings: Any) -> DeletionRunner:
        return DeletionRunner(
            cast(UnitOfWorkFactory, WatchedUnits(self.units, faults)),
            cast(ObjectStore, Watched(self.objects, "files", faults)),
            cast(IndexPurge, Watched(self.index, "index", faults)),
            cast(DeletionLedger, Watched(self.ledger, "ledger", faults)),
            settings=RunnerSettings(
                **{"retry_delay": timedelta(0), "busy_delay": timedelta(0), **settings}
            ),
        )

    def run(
        self, request: UUID, faults: Faults, worker: str = "worker", **settings: Any
    ) -> DeletionRequest | None:
        """One pass of a worker that takes the request, if it can have it."""
        with self.units.begin(self.lab.tenant_id) as uow:
            if not uow.lifecycle.lease_deletion(request, worker, timedelta(minutes=15)):
                return None
        return self.runner(faults, **settings).run(self.lab.tenant_id, request, worker)

    def lease_runs_out(self, request: UUID) -> None:
        with self.owner_engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE deletion_requests SET lease_expires_at = now() - interval '1 second' "
                    "WHERE id = :id AND lease_owner IS NOT NULL"
                ),
                {"id": request},
            )

    # ------------------------------------------------------------------ a target
    def point(self, paper: UUID) -> IndexPoint:
        return IndexPoint(
            chunk_id=uuid4(),
            paper_id=paper,
            paper_version_id=uuid4(),
            parse_run_id=uuid4(),
            chunk_type=ChunkType.TEXT,
            section_kind=None,
            page_start=1,
            page_end=1,
            content_hash="0" * 64,
            chunker_version="planted",
            projection_version=1,
            dense=HashingEmbedder().embed_query("a passage"),
            sparse=Bm25Encoder().document("a passage"),
        )

    def workspace(self) -> tuple[UUID, UUID]:
        """A small workspace with rows, files and index points, asked to be deleted.
        Returns (workspace, request)."""
        name = f"Doomed {uuid4()}"
        lab = self.lab
        created = lab.admin.post(
            "/workspaces", {"organization_id": str(lab.organization_id), "name": name}
        )
        base, workspace = f"/workspaces/{created['id']}", UUID(created["id"])
        lab.researcher.post(f"{base}/projects", {"name": "A project"})
        paper = lab.researcher.post(
            f"{base}/papers", {"title": "A paper", "publication_type": "preprint"}
        )
        for file in ("papers/one.pdf", "papers/two.pdf", "parses/one.json.gz"):
            self.objects.put(f"{self.prefix(workspace)}{file}", b"content", "application/pdf")
        scope = IndexScope(lab.tenant_id, workspace)
        self.index.upsert(scope, [self.point(UUID(paper["id"])) for _ in range(3)])
        request = lab.admin.post(f"{base}/deletion", {"confirm_name": name}, 202)
        return workspace, UUID(request["id"])

    def prefix(self, workspace: UUID) -> str:
        return f"tenants/{self.lab.tenant_id}/workspaces/{workspace}/"

    def left_of(self, workspace: UUID) -> dict[str, int]:
        """What is left of a workspace, anywhere, besides the record that it was deleted."""
        rows = rows_of(self.owner_engine, workspace, "workspace_id")
        found = {
            table: count
            for table, count in rows.items()
            if count and table not in {"audit_events", "deletion_requests"}
        }
        with self.owner_engine.connect() as connection:
            found["workspaces"] = connection.execute(
                text("SELECT count(*) FROM workspaces WHERE id = :id"), {"id": workspace}
            ).scalar_one()
        found["files"] = int(self.objects.has_prefix(self.prefix(workspace)))
        found["index_points"] = self.index.count(self.lab.tenant_id, workspace)
        return {name: count for name, count in found.items() if count}


@pytest.fixture(scope="module")
def rig(
    test_database: TestDatabaseSettings,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
) -> Iterator[Rig]:
    for client in lifecycle_client(test_database, object_root):
        lab = _lab(client, owner_engine, "recovery")
        yield Rig(
            client,
            owner_engine,
            PostgresUnitOfWorkFactory(app_engine),
            FilesystemBlobStore(object_root),
            lab,
        )


def test_a_worker_that_dies_at_any_moment_is_replaced_and_nothing_is_left(rig: Rig) -> None:
    moments: list[str] = []
    for crash_at in itertools.count(1):
        workspace, request = rig.workspace()
        faults = Faults(crash_at=crash_at)
        try:
            done = rig.run(request, faults, "first")
        except Crash as crash:
            moments.append(str(crash))
        else:
            # It ran to its end: every moment before it has been tried.
            assert done is not None
            assert done.state is DeletionState.COMPLETED
            assert rig.left_of(workspace) == {}
            break
        # Nobody can take the request while its worker may still be alive.
        with rig.units.begin(rig.lab.tenant_id) as uow:
            before = uow.lifecycle.get_deletion(request)
            assert before is not None
            if before.lease_owner is not None:
                assert not uow.lifecycle.lease_deletion(request, "second", timedelta(minutes=1))
        rig.lease_runs_out(request)
        if before.state is not DeletionState.COMPLETED:
            after = rig.run(request, Faults(), "second")
            assert after is not None, moments[-1]
            assert after.state is DeletionState.COMPLETED, moments[-1]
        assert rig.left_of(workspace) == {}, moments[-1]
        entry = rig.ledger.read(request)
        assert entry is not None
        assert entry.state is DeletionState.COMPLETED
        with rig.owner_engine.connect() as connection:
            told = connection.execute(
                text(
                    "SELECT count(*) FROM audit_events "
                    "WHERE object_id = :id AND action = 'deletion.completed'"
                ),
                {"id": request},
            ).scalar_one()
        assert told == 1, moments[-1]
    # The moments that matter were among them.
    for name in ("files.delete_prefix", "index.purge", "ledger.write", "transaction"):
        assert {f"before {name}", f"after {name}"} <= set(moments)
    assert len(moments) > 30


def test_the_ledger_names_a_deletion_before_its_first_file_goes(rig: Rig) -> None:
    """A database restored to that moment describes files that no longer exist. Only the ledger
    can then say that the rest has to go too."""
    workspace, request = rig.workspace()
    seen: list[tuple[DeletionState | None, bool]] = []

    def look() -> None:
        entry = rig.ledger.read(request)
        files = rig.objects.has_prefix(rig.prefix(workspace))
        seen.append((entry.state if entry is not None else None, files))

    assert rig.run(request, Faults(during={"files.delete_prefix": look})) is not None
    assert seen == [(DeletionState.RUNNING, True)]


@pytest.mark.parametrize(
    ("outage", "step"),
    [
        ("ledger.write", DeletionStep.STOP),
        ("files.delete_prefix", DeletionStep.FILES),
        ("index.purge", DeletionStep.VECTORS),
    ],
)
def test_a_store_that_does_not_answer_is_tried_again_until_it_does(
    rig: Rig, outage: str, step: DeletionStep
) -> None:
    workspace, request = rig.workspace()
    faults = Faults(unavailable=outage)
    for attempt in (1, 2):
        waiting = rig.run(request, faults)
        assert waiting is not None
        assert (waiting.state, waiting.step) == (DeletionState.RUNNING, step)
        assert (waiting.attempts, waiting.lease_owner) == (attempt, None)
        assert waiting.last_error == "UnavailableError: it does not answer"
    # The rows go last: they still say what else there is to remove.
    assert "papers" in rig.left_of(workspace)
    [shown] = [
        item for item in rig.lab.admin.get("/deletions")["items"] if item["id"] == str(request)
    ]
    assert (shown["state"], shown["retrying"]) == ("running", True)
    done = rig.run(request, Faults())
    assert done is not None
    assert (done.state, done.last_error) == (DeletionState.COMPLETED, None)
    assert rig.left_of(workspace) == {}


def test_the_time_between_attempts_grows(rig: Rig) -> None:
    _, request = rig.workspace()
    faults = Faults(unavailable="index.purge")
    waits = []
    for _ in range(3):
        rig.run(request, faults, retry_delay=timedelta(seconds=30))
        with rig.owner_engine.connect() as connection:
            waits.append(
                connection.execute(
                    text(
                        "SELECT round(extract(epoch FROM available_at - now()) / 30) "
                        "FROM deletion_requests WHERE id = :id"
                    ),
                    {"id": request},
                ).scalar_one()
            )
    assert waits == [1, 2, 4]


def test_a_large_deletion_is_done_in_many_short_passes(rig: Rig) -> None:
    """With the smallest slice and batches, each pass does one thing and hands the request
    back, so other work of the worker is never held up for long."""
    workspace, request = rig.workspace()
    small: dict[str, Any] = {"slice": timedelta(0), "row_batch": 1, "object_batch": 1}
    passes = 0
    counts: dict[str, Any] = {}
    while rig.left_of(workspace) or passes == 0:
        now = rig.run(request, Faults(), **small)
        assert now is not None
        assert now.lease_owner is None
        counts = dict(now.counts)
        passes += 1
        assert passes < 200
    assert passes > 10
    done = rig.run(request, Faults())
    assert done is not None
    assert done.state is DeletionState.COMPLETED
    assert (counts["files"], counts["index_points"]) == (3, 3)


def test_a_worker_that_lost_its_lease_stops_where_it_is(rig: Rig) -> None:
    """It stalled, and another worker has the request. Two of them must not both count what
    they remove or both declare the end."""
    workspace, request = rig.workspace()

    def another_worker_takes_over() -> None:
        rig.lease_runs_out(request)
        with rig.units.begin(rig.lab.tenant_id) as uow:
            assert uow.lifecycle.lease_deletion(request, "other", timedelta(minutes=1))

    stalled = rig.run(
        request, Faults(during={"files.delete_prefix": another_worker_takes_over}), "stalled"
    )
    assert stalled is not None
    assert (stalled.lease_owner, stalled.step) == ("other", DeletionStep.FILES)
    assert stalled.counts == {}
    assert "papers" in rig.left_of(workspace)
    done = rig.runner(Faults()).run(rig.lab.tenant_id, request, "other")
    assert done is not None
    assert done.state is DeletionState.COMPLETED
    assert rig.left_of(workspace) == {}


def test_a_file_and_a_point_that_arrive_late_are_removed_before_the_end(rig: Rig) -> None:
    """Something that began before the workspace was closed writes after the sweep."""
    workspace, request = rig.workspace()

    def write_late() -> None:
        rig.objects.put(f"{rig.prefix(workspace)}papers/late.pdf", b"late", "application/pdf")

    def index_late() -> None:
        rig.index.upsert(IndexScope(rig.lab.tenant_id, workspace), [rig.point(uuid4())])

    faults = Faults(during={"index.purge": write_late})
    paused = rig.run(request, faults, slice=timedelta(0))
    while paused is not None and paused.step is not DeletionStep.VERIFY:
        paused = rig.run(request, faults, slice=timedelta(0))
    index_late()
    assert set(rig.left_of(workspace)) == {"files", "index_points"}
    done = rig.run(request, faults)
    assert done is not None
    assert done.state is DeletionState.COMPLETED
    assert rig.left_of(workspace) == {}


# --------------------------------------------------------------- indexing meets deletion
class SlowEmbedder:
    """Embeds, and lets something happen while it is at it."""

    def __init__(self, meanwhile: Callable[[], object]) -> None:
        self._inner = HashingEmbedder()
        self._meanwhile = meanwhile

    @property
    def identity(self) -> EmbedderIdentity:
        return self._inner.identity

    def embed_documents(self, texts: Sequence[str]) -> list[tuple[float, ...]]:
        self._meanwhile()
        return self._inner.embed_documents(texts)

    def embed_query(self, query: str) -> tuple[float, ...]:
        return self._inner.embed_query(query)


def test_vectors_computed_while_their_workspace_was_deleted_do_not_stay(
    rig: Rig, app_engine: Engine, object_root: Path
) -> None:
    lab = _lab(rig.client, rig.owner_engine, "indexing")
    uploaded = lab.researcher.upload(f"{lab.base}/uploads", sample_paper(), filename="a.pdf")
    run_worker(rig.client, app_engine, object_root)
    index = rig.index
    points = index.count(lab.tenant_id, lab.workspace_id)
    assert points > 0

    def delete_the_workspace() -> None:
        lab.admin.post(f"{lab.base}/deletion", {"confirm_name": "World models"}, 202)
        work(rig.client)
        assert lab.admin.get("/deletions")["items"][0]["state"] == "completed"
        assert index.count(lab.tenant_id, lab.workspace_id) == 0

    service = IndexingService(
        PostgresUnitOfWorkFactory(app_engine),
        lambda tenant: TenantScopedStore(rig.objects, tenant),
        cast(Embedder, SlowEmbedder(delete_the_workspace)),
        index,
    )
    service.index_version(
        lab.tenant_id, lab.workspace_id, UUID(uploaded["version"]["id"]), force=True
    )
    assert index.count(lab.tenant_id, lab.workspace_id) == 0
