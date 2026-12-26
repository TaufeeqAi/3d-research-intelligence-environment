"""The operator's commands: deleting a tenant, recovering after a restore, and retention
(ADR-031, docs/architecture/data-lifecycle.md).

Everything runs through ``app.cli``, the way an operator or a scheduler runs it.
"""

import json
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app import cli
from app.core.config import Settings
from app.domain.vocabulary import DeletionState
from app.infrastructure.storage import FilesystemBlobStore
from app.infrastructure.storage.ledger import StoredDeletionLedger
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab
from tests.integration.lifecycle_lab import (
    full_lab,
    lifecycle_client,
    rows_of,
    tables_mentioning,
    work,
)


@dataclass(frozen=True)
class Finished:
    status: int
    lines: list[dict[str, Any]]
    error: str


type Command = Callable[..., Finished]


@pytest.fixture
def command(
    test_database: TestDatabaseSettings,
    owner_engine: Engine,
    object_root: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> Command:
    def run(*arguments: str, **changes: Any) -> Finished:
        values: dict[str, Any] = {
            "database_url": test_database.app_database_url,
            "migration_database_url": test_database.database_url,
            "storage_backend": "filesystem",
            "storage_path": str(object_root),
            "vector_backend": "memory",
            "deletion_grace_days": 0,
            "deletion_settle_seconds": 0,
            **changes,
        }
        settings = Settings(_env_file=None, environment="test", **values)
        monkeypatch.setattr(cli, "get_settings", lambda: settings)
        capsys.readouterr()
        status = cli.main(list(arguments))
        captured = capsys.readouterr()
        lines = [json.loads(line) for line in captured.out.splitlines()]
        return Finished(status, lines, captured.err)

    return run


@pytest.fixture(scope="module")
def fast(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Iterator[TestClient]:
    yield from lifecycle_client(test_database, object_root)


@pytest.fixture
def lab(fast: TestClient, owner_engine: Engine) -> Lab:
    return _lab(fast, owner_engine, "operated")


# -------------------------------------------------------------------------- a tenant
def test_an_operator_deletes_a_tenant_and_only_the_record_of_it_remains(
    fast: TestClient,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
    command: Command,
    lab: Lab,
) -> None:
    made = full_lab(fast, owner_engine, app_engine, object_root, "leaving")
    tenant = made.lab.tenant_id
    index = fast.app.state.search_index  # type: ignore[attr-defined]
    untouched = rows_of(owner_engine, lab.tenant_id)
    assert index.count(tenant, None) > 0

    # Without the name it only says what would go.
    shown = command("delete-tenant", "--tenant-id", str(tenant))
    assert shown.status == 0
    assert shown.lines[0]["requested"] is False
    assert shown.lines[0]["name"] == "Leaving Lab"
    assert shown.lines[0]["removes"]["people"] == 4
    wrong = command("delete-tenant", "--tenant-id", str(tenant), "--confirm-name", "leaving lab")
    assert (wrong.status, wrong.lines) == (1, [])
    assert "nothing was deleted" in wrong.error
    made.lab.viewer.get(made.lab.base)

    asked = command("delete-tenant", "--tenant-id", str(tenant), "--confirm-name", "Leaving Lab")
    assert asked.status == 0
    assert asked.lines[0]["requested"] is True
    # Nobody of the tenant can sign in any more.
    assert made.lab.admin.request("GET", "/workspaces").status_code in {401, 403}
    work(fast)

    left = {table: count for table, count in rows_of(owner_engine, tenant).items() if count}
    assert left == {"deletion_requests": 1}
    assert set(tables_mentioning(owner_engine, str(tenant))) == {"deletion_requests"}
    assert tables_mentioning(owner_engine, made.idea, made.lab.slug) == {}
    assert index.count(tenant, None) == 0
    assert not FilesystemBlobStore(object_root).has_prefix(f"tenants/{tenant}/")
    assert rows_of(owner_engine, lab.tenant_id) == untouched

    [record] = [r for r in command("list-deletions").lines if r["tenant_id"] == str(tenant)]
    assert (record["kind"], record["state"]) == ("tenant", "completed")
    assert record["counts"]["records"]["users"] == 4
    assert record["counts"]["index_points"] > 0
    assert "Leaving" not in json.dumps(record)


def test_a_tenant_s_deletion_can_be_called_off_in_the_grace_period(
    fast: TestClient, object_root: Path, command: Command, lab: Lab
) -> None:
    arguments = ("delete-tenant", "--tenant-id", str(lab.tenant_id), "--confirm-name")
    command(*arguments, "Operated Lab", deletion_grace_days=7)
    work(fast)
    [waiting] = [
        r for r in command("list-deletions", "--open").lines if r["tenant_id"] == str(lab.tenant_id)
    ]
    assert waiting["state"] == "pending"
    again = command(*arguments, "Operated Lab")
    assert "already waiting" in again.error
    cancelled = command("cancel-tenant-deletion", "--tenant-id", str(lab.tenant_id))
    assert cancelled.lines[0]["state"] == "cancelled"
    lab.admin.get(lab.base)
    # The worker tells the ledger, so that a restored backup does not bring the request back.
    work(fast)
    ledger = StoredDeletionLedger(FilesystemBlobStore(object_root))
    entry = ledger.read(UUID(waiting["request_id"]))
    assert entry is not None
    assert entry.state is DeletionState.CANCELLED
    assert "not found" in command(
        "cancel-tenant-deletion", "--tenant-id", str(lab.tenant_id)
    ).error  # fmt: skip


def test_a_tenant_that_does_not_exist_is_an_error(command: Command) -> None:
    unknown = command("delete-tenant", "--tenant-id", str(uuid4()))
    assert (unknown.status, unknown.lines) == (1, [])


# ---------------------------------------------------------------- after a restore
def _restore_workspace(engine: Engine, objects: FilesystemBlobStore, lab: Lab) -> None:
    """What a restored backup brings back: rows and files from before the deletion."""
    with engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO workspaces (id, tenant_id, organization_id, name) "
                "VALUES (:workspace, :tenant, :organization, 'World models')"
            ),
            {
                "workspace": lab.workspace_id,
                "tenant": lab.tenant_id,
                "organization": lab.organization_id,
            },
        )
        connection.execute(
            text(
                "INSERT INTO papers (tenant_id, workspace_id, title, publication_type) "
                "VALUES (:tenant, :workspace, 'Back from the dead', 'preprint')"
            ),
            {"workspace": lab.workspace_id, "tenant": lab.tenant_id},
        )
    objects.put(
        f"tenants/{lab.tenant_id}/workspaces/{lab.workspace_id}/papers/a.pdf",
        b"%PDF", "application/pdf",
    )  # fmt: skip


def _forget_requests(engine: Engine, lab: Lab) -> None:
    """The restored database is older than the request, so it has no record of it."""
    with engine.begin() as connection:
        connection.execute(
            text("ALTER TABLE deletion_requests DISABLE TRIGGER deletion_requests_rules")
        )
        connection.execute(
            text("DELETE FROM deletion_requests WHERE tenant_id = :tenant"),
            {"tenant": lab.tenant_id},
        )
        connection.execute(
            text("ALTER TABLE deletion_requests ENABLE TRIGGER deletion_requests_rules")
        )


def _about(finished: Finished, lab: Lab) -> list[dict[str, Any]]:
    return [line for line in finished.lines if line.get("tenant_id") == str(lab.tenant_id)]


@pytest.mark.parametrize("source", ["ledger", "database", "file"])
def test_a_restored_backup_loses_again_what_had_been_deleted(
    fast: TestClient,
    owner_engine: Engine,
    object_root: Path,
    tmp_path: Path,
    command: Command,
    lab: Lab,
    source: str,
) -> None:
    """Any one of the three records is enough: the ledger next to the files, the request in a
    database that is newer than the restored files, or a list kept outside the system."""
    objects = FilesystemBlobStore(object_root)
    second = lab.admin.post(
        "/workspaces", {"organization_id": str(lab.organization_id), "name": "Robotics"}
    )
    request = lab.admin.post(f"{lab.base}/deletion", {"confirm_name": "World models"}, 202)
    work(fast)
    kept = tmp_path / "deletions.jsonl"
    kept.write_text(
        "\n".join(json.dumps(line) for line in _about(command("list-deletions"), lab)),
        encoding="utf-8",
    )
    nothing = _about(command("reapply-deletions"), lab)
    assert nothing == []

    _restore_workspace(owner_engine, objects, lab)
    if source != "database":
        _forget_requests(owner_engine, lab)
    if source != "ledger":
        objects.delete(f"deletion-ledger/{request['id']}.json")
    arguments = ["reapply-deletions"]
    if source == "file":
        assert _about(command("reapply-deletions", "--dry-run"), lab) == []
        arguments += ["--ledger-file", str(kept)]

    [planned] = _about(command(*arguments, "--dry-run"), lab)
    assert (planned["outcome"], planned["records"], planned["had_files"]) == (
        "would_delete", 2, True,
    )  # fmt: skip
    lab.viewer.get(lab.base)  # a dry run changes nothing
    done = command(*arguments)
    assert done.status == 0
    assert [line["outcome"] for line in _about(done, lab)] == ["deleted"]
    lab.viewer.get(lab.base, 404)
    assert not objects.has_prefix(f"tenants/{lab.tenant_id}/workspaces/{lab.workspace_id}/")
    lab.viewer.get(f"/workspaces/{second['id']}")
    assert _about(command(*arguments), lab) == []


def test_a_request_that_was_cancelled_after_the_backup_does_not_run_after_a_restore(
    fast: TestClient, owner_engine: Engine, command: Command, lab: Lab
) -> None:
    """The backup was made in the grace period: it holds the request, and a suspended
    workspace. The cancellation is known to the ledger only."""
    request = lab.admin.post(f"{lab.base}/deletion", {"confirm_name": "World models"}, 202)
    lab.admin.post(f"{lab.base}/deletions/{request['id']}/cancel", {}, 200)
    work(fast)  # writes the cancellation to the ledger

    def back_to_the_grace_period() -> None:
        with owner_engine.begin() as connection:
            connection.execute(
                text("ALTER TABLE deletion_requests DISABLE TRIGGER deletion_requests_rules")
            )
            connection.execute(
                text(
                    "UPDATE deletion_requests SET state = 'pending', cancelled_at = NULL, "
                    "cancelled_by = NULL, ledger_at = NULL WHERE id = :id"
                ),
                {"id": request["id"]},
            )
            connection.execute(
                text("ALTER TABLE deletion_requests ENABLE TRIGGER deletion_requests_rules")
            )
            connection.execute(
                text("UPDATE workspaces SET status = 'suspended' WHERE id = :id"),
                {"id": lab.workspace_id},
            )

    # Even when nobody ran the command: the worker looks at the ledger before it begins.
    back_to_the_grace_period()
    work(fast)
    assert lab.viewer.get(lab.base)["status"] == "active"
    assert lab.admin.get(f"{lab.base}/deletions")["items"][0]["state"] == "cancelled"

    back_to_the_grace_period()
    assert [line["outcome"] for line in _about(command("reapply-deletions", "--dry-run"), lab)] == [
        "would_cancel"
    ]
    assert [line["outcome"] for line in _about(command("reapply-deletions"), lab)] == ["cancelled"]
    assert lab.viewer.get(lab.base)["status"] == "active"


def test_a_damaged_ledger_file_stops_the_command_before_anything_is_deleted(
    tmp_path: Path, command: Command, lab: Lab
) -> None:
    good = {
        "request_id": str(uuid4()), "kind": "workspace", "tenant_id": str(lab.tenant_id),
        "workspace_id": str(lab.workspace_id), "state": "completed",
        "requested_at": "2026-12-24T10:00:00+00:00",
    }  # fmt: skip
    damaged = {name: value for name, value in good.items() if name != "workspace_id"}
    file = tmp_path / "deletions.jsonl"
    file.write_text(json.dumps(good) + "\n" + json.dumps(damaged), encoding="utf-8")
    refused = command("reapply-deletions", "--ledger-file", str(file))
    assert (refused.status, refused.lines) == (1, [])
    lab.viewer.get(lab.base)
    missing = command("reapply-deletions", "--ledger-file", str(tmp_path / "none"))
    assert "cannot be read" in missing.error


# ------------------------------------------------------------------------- retention
def _age(engine: Engine, table: str, column: str, lab: Lab, by: timedelta) -> None:
    """Make every row of the lab older. Triggers protect history, so the owner lifts them."""
    with engine.begin() as connection:
        connection.execute(text(f"ALTER TABLE {table} DISABLE TRIGGER USER"))
        connection.execute(
            text(f"UPDATE {table} SET {column} = {column} - :by WHERE tenant_id = :tenant"),  # noqa: S608
            {"by": by, "tenant": lab.tenant_id},
        )
        connection.execute(text(f"ALTER TABLE {table} ENABLE TRIGGER USER"))


def test_retention_removes_what_is_past_its_period_and_nothing_else(
    fast: TestClient, owner_engine: Engine, object_root: Path, command: Command, lab: Lab
) -> None:
    lab.accepted_claim()
    export = lab.admin.post(f"{lab.base}/exports", None, 202)
    work(fast)
    file = f"tenants/{lab.tenant_id}/workspaces/{lab.workspace_id}/exports/{export['id']}.zip"
    objects = FilesystemBlobStore(object_root)
    assert objects.exists(file)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE outbox_events SET processed_at = now() - interval '31 days' "
                "WHERE tenant_id = :tenant AND id IN "
                "(SELECT id FROM outbox_events WHERE tenant_id = :tenant ORDER BY id LIMIT 2)"
            ),
            {"tenant": lab.tenant_id},
        )
    _age(owner_engine, "data_exports", "expires_at", lab, timedelta(days=4))
    _age(owner_engine, "audit_events", "created_at", lab, timedelta(days=731))
    fresh = lab.paper(title="Added today")
    before = rows_of(owner_engine, lab.tenant_id)
    old_events = before["audit_events"] - 1

    planned = command("apply-retention", "--dry-run").lines[0]
    assert planned["dry_run"] is True
    assert planned["expired_export_files"] >= 1
    assert planned["outbox_events"] >= 2
    assert planned["audit_events"] >= old_events
    assert rows_of(owner_engine, lab.tenant_id) == before
    assert objects.exists(file)

    done = command("apply-retention")
    assert done.status == 0
    assert done.lines[0]["audit_events"] == planned["audit_events"]
    assert not objects.exists(file)
    after = rows_of(owner_engine, lab.tenant_id)
    # Besides the event of today: one says that the export expired, one what was removed.
    assert after["audit_events"] == 3
    grown = {"audit_events", "outbox_events"}
    assert {t: n for t, n in after.items() if t not in grown} == {
        t: n for t, n in before.items() if t not in grown
    }
    assert lab.viewer.get(f"{lab.base}/papers/{fresh['id']}")["title"] == "Added today"
    with owner_engine.connect() as connection:
        delivered = connection.execute(
            text(
                "SELECT count(*) FROM outbox_events WHERE tenant_id = :tenant "
                "AND processed_at < now() - interval '30 days'"
            ),
            {"tenant": lab.tenant_id},
        ).scalar_one()
        assert delivered == 0
        [told] = connection.execute(
            text(
                "SELECT after_summary FROM audit_events "
                "WHERE tenant_id = :tenant AND action = 'retention.applied'"
            ),
            {"tenant": lab.tenant_id},
        ).scalars()
    assert told["events_removed"] == old_events
    lab.admin.get(f"{lab.base}/exports/{export['id']}/content", 404)
    assert command("apply-retention").lines[0]["audit_events"] == 0


def test_the_records_of_deletions_are_kept_whatever_their_age(
    fast: TestClient, owner_engine: Engine, command: Command, lab: Lab
) -> None:
    """A backup that is older than the audit period still needs them."""
    request = lab.admin.post(f"{lab.base}/deletion", {"confirm_name": "World models"}, 202)
    work(fast)
    with owner_engine.begin() as connection:
        connection.execute(text("ALTER TABLE deletion_requests DISABLE TRIGGER USER"))
        connection.execute(
            text(
                "UPDATE deletion_requests SET requested_at = requested_at - interval '9 years', "
                "finished_at = finished_at - interval '9 years' WHERE id = :id"
            ),
            {"id": request["id"]},
        )
        connection.execute(text("ALTER TABLE deletion_requests ENABLE TRIGGER USER"))
    command("apply-retention")
    listed = {UUID(line["request_id"]) for line in command("list-deletions").lines}
    assert UUID(request["id"]) in listed
