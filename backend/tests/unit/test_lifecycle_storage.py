"""Removing stored files by prefix, and the deletion ledger (ADR-031).

Deleting by prefix is the most dangerous thing the object store can do, so most of these tests
are about what it refuses.
"""

from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest

from app.domain.common.errors import (
    InvalidInputError,
    NotFoundError,
    PermissionDeniedError,
    UnavailableError,
)
from app.domain.lifecycle.models import LedgerEntry, LifecycleTarget
from app.domain.vocabulary import DeletionState
from app.infrastructure.storage import FilesystemBlobStore, TenantScopedStore
from app.infrastructure.storage.ledger import StoredDeletionLedger, parse_entry

TENANT, OTHER = uuid4(), uuid4()
WORKSPACE, PROJECT = uuid4(), uuid4()
PDF = "application/pdf"


@pytest.fixture
def store(tmp_path: Path) -> FilesystemBlobStore:
    return FilesystemBlobStore(tmp_path / "objects")


def workspace_key(name: str, tenant: UUID = TENANT, workspace: UUID = WORKSPACE) -> str:
    return f"tenants/{tenant}/workspaces/{workspace}/{name}"


@pytest.mark.parametrize(
    "prefix",
    [
        "",
        "/",
        "tenants/",
        "tenants/x/",
        f"tenants/{TENANT}",
        f"tenants/{TENANT}/workspaces/",
        f"tenants/{TENANT}/workspaces/{WORKSPACE}",
        f"tenants/{TENANT}/workspaces/{WORKSPACE}/papers/",
        f"tenants/{TENANT}/../{OTHER}/",
        f"tenants/{TENANT}/\n",
        "deletion-ledger/",
    ],
)
def test_only_a_whole_tenant_workspace_or_project_can_be_deleted_by_prefix(
    store: FilesystemBlobStore, prefix: str
) -> None:
    store.put(workspace_key("a.pdf"), b"a", PDF)
    with pytest.raises(PermissionDeniedError):
        store.delete_prefix(prefix, 10)
    with pytest.raises(PermissionDeniedError):
        store.has_prefix(prefix)
    assert store.exists(workspace_key("a.pdf"))


def test_deleting_a_prefix_removes_everything_under_it_and_nothing_beside_it(
    store: FilesystemBlobStore,
) -> None:
    mine = [workspace_key(name) for name in ("a.pdf", "papers/b.pdf", "papers/deep/c.json")]
    beside = [
        workspace_key("a.pdf", workspace=uuid4()),
        workspace_key("a.pdf", tenant=OTHER),
        f"tenants/{TENANT}/note.txt",
    ]
    for key in [*mine, *beside]:
        store.put(key, key.encode(), PDF)
    prefix = LifecycleTarget.of(TENANT, WORKSPACE).files_prefix
    assert store.has_prefix(prefix)
    # In rounds, so that a large workspace does not take one endless call.
    assert [store.delete_prefix(prefix, 2) for _ in range(3)] == [2, 1, 0]
    assert not store.has_prefix(prefix)
    assert not any(store.exists(key) for key in mine)
    assert all(store.get(key) == key.encode() for key in beside)


def test_an_unfinished_write_is_found_and_deleted_too(
    store: FilesystemBlobStore, tmp_path: Path
) -> None:
    store.put(workspace_key("a.pdf"), b"a", PDF)
    folder = tmp_path / "objects" / workspace_key("")
    (folder / "b.pdf.partial").write_bytes(b"half of a paper")
    prefix = LifecycleTarget.of(TENANT, WORKSPACE).files_prefix
    assert store.delete_prefix(prefix, 10) == 2
    assert not store.has_prefix(prefix)


def test_a_file_is_stored_from_disk_in_blocks(store: FilesystemBlobStore, tmp_path: Path) -> None:
    source = tmp_path / "large.zip"
    source.write_bytes(b"x" * (3 * 1024 * 1024 + 5))
    blocks: list[None] = []
    store.put_file(workspace_key("large.zip"), source, PDF, lambda: blocks.append(None))
    assert len(blocks) == 4
    with store.open(workspace_key("large.zip")) as stream:
        assert stream.read() == source.read_bytes()
    store.delete(workspace_key("large.zip"))
    store.delete(workspace_key("large.zip"))  # gone already, which is what was asked for
    with pytest.raises(NotFoundError):
        store.open(workspace_key("large.zip"))


def test_a_copy_that_is_stopped_leaves_no_object(
    store: FilesystemBlobStore, tmp_path: Path
) -> None:
    source = tmp_path / "large.zip"
    source.write_bytes(b"x" * 10)

    def stop() -> None:
        raise RuntimeError("the lease was lost")

    with pytest.raises(RuntimeError):
        store.put_file(workspace_key("large.zip"), source, PDF, stop)
    assert not store.has_prefix(LifecycleTarget.of(TENANT, WORKSPACE).files_prefix)


# ----------------------------------------------------------------------------- ledger
def entry(state: DeletionState = DeletionState.RUNNING) -> LedgerEntry:
    return LedgerEntry(
        request_id=uuid4(),
        target=LifecycleTarget.of(TENANT, WORKSPACE, PROJECT),
        state=state,
        requested_at=datetime(2026, 12, 24, 10, tzinfo=UTC),
    )


def test_the_ledger_keeps_the_last_state_of_every_request(store: FilesystemBlobStore) -> None:
    ledger = StoredDeletionLedger(store)
    first, second = entry(), entry(DeletionState.CANCELLED)
    ledger.write(first)
    ledger.write(second)
    done = LedgerEntry(
        first.request_id, first.target, DeletionState.COMPLETED, first.requested_at,
        datetime(2026, 12, 31, 10, tzinfo=UTC),
    )  # fmt: skip
    ledger.write(done)
    assert ledger.read(first.request_id) == done
    assert ledger.read(uuid4()) is None
    assert {e.request_id: e for e in ledger.entries()} == {
        first.request_id: done,
        second.request_id: second,
    }


def test_the_ledger_outlives_the_deletion_of_the_tenant_s_files(
    store: FilesystemBlobStore,
) -> None:
    ledger = StoredDeletionLedger(store)
    kept = entry()
    ledger.write(kept)
    store.put(workspace_key("a.pdf"), b"a", PDF)
    store.delete_prefix(LifecycleTarget.of(TENANT).files_prefix, 100)
    assert ledger.read(kept.request_id) == kept


def test_a_tenant_s_view_of_the_store_cannot_reach_the_ledger(store: FilesystemBlobStore) -> None:
    """The ledger names what a restored database must delete. Whoever can write to it can have
    another tenant's data deleted after the next recovery."""
    written = entry()
    StoredDeletionLedger(store).write(written)
    key = f"deletion-ledger/{written.request_id}.json"
    view = TenantScopedStore(store, TENANT)
    with pytest.raises(PermissionDeniedError):
        view.get(key)
    with pytest.raises(PermissionDeniedError):
        view.put(key, b"{}", "application/json")
    with pytest.raises(PermissionDeniedError):
        view.exists(key)


@pytest.mark.parametrize(
    "data",
    [
        b"not json",
        b"[]",
        b"{}",
        f'{{"request_id": "{uuid4()}", "tenant_id": "{TENANT}", "kind": "project", '
        '"state": "completed", "requested_at": "2026-12-24T10:00:00+00:00"}',
        f'{{"request_id": "{uuid4()}", "tenant_id": "{TENANT}", "kind": "tenant", '
        '"state": "gone", "requested_at": "2026-12-24T10:00:00+00:00"}',
    ],
)
def test_a_damaged_ledger_entry_is_an_error_and_never_a_wider_deletion(
    data: bytes | str,
) -> None:
    """The fourth one lost the identifiers of its project. Read leniently, it would name the
    whole tenant."""
    with pytest.raises(InvalidInputError):
        parse_entry(data)


def test_a_file_that_could_not_be_written_whole_leaves_nothing_behind(
    store: FilesystemBlobStore, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def disk_full(path: Path, data: bytes) -> int:
        with path.open("wb") as file:
            file.write(data[:3])
        raise OSError("no space left on device")

    monkeypatch.setattr(Path, "write_bytes", disk_full)
    with pytest.raises(UnavailableError):
        store.put(workspace_key("a.pdf"), b"%PDF-1.7", PDF)

    assert [path for path in tmp_path.rglob("*") if path.is_file()] == []


def test_a_tenant_cannot_remove_a_file_of_another(store: FilesystemBlobStore) -> None:
    key = workspace_key("a.pdf")
    store.put(key, b"%PDF-1.7", PDF)
    with pytest.raises(PermissionDeniedError):
        TenantScopedStore(store, OTHER).delete(key)
    assert store.exists(key)

    TenantScopedStore(store, TENANT).delete(key)
    assert not store.exists(key)
