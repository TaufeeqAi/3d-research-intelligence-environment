"""Exports of a workspace and of a project (ADR-031, SEC-DP-5).

What is in the archive, what must never be, who can have it and for how long.
"""

import hashlib
import io
import json
import zipfile
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.application.lifecycle.export import ExportRunner, ExportSettings
from app.domain.common.errors import UnavailableError
from app.domain.vocabulary import Role
from app.infrastructure.postgres.exports import (
    EXPORTED_TABLES,
    PROJECT_SELECTION,
    PostgresExportReader,
    PostgresExportSource,
    exported_columns,
)
from app.infrastructure.postgres.provisioning import add_user
from app.infrastructure.postgres.repositories.lifecycle import PostgresLifecycleRepository
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage import FilesystemBlobStore
from tests.integration.conftest import Api, Lab, TestDatabaseSettings, _lab, as_tenant
from tests.integration.lifecycle_lab import (
    SEALED_LABEL,
    FullLab,
    full_lab,
    lifecycle_client,
    owned_records,
    rows_of,
    work,
)
from tests.support.pdf import sample_paper, second_paper

NEXT_DOOR = "Lisbon robotics"


@pytest.fixture(scope="module")
def fast(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Iterator[TestClient]:
    yield from lifecycle_client(test_database, object_root)


@pytest.fixture(scope="module")
def made(fast: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path) -> FullLab:
    made = full_lab(fast, owner_engine, app_engine, object_root, "exporting")
    # Another workspace of the same tenant: no export may have any of it.
    lab = made.lab
    second = lab.admin.post(
        "/workspaces", {"organization_id": str(lab.organization_id), "name": NEXT_DOOR}
    )
    base = f"/workspaces/{second['id']}"
    lab.researcher.post(f"{base}/projects", {"name": NEXT_DOOR})
    lab.researcher.post(f"{base}/papers", {"title": NEXT_DOOR, "publication_type": "preprint"})
    return made


@pytest.fixture
def small(fast: TestClient, owner_engine: Engine) -> Lab:
    return _lab(fast, owner_engine, "compact")


@dataclass(frozen=True)
class Archive:
    """A downloaded export, unpacked."""

    export: dict[str, Any]
    manifest: dict[str, Any]
    contents: dict[str, bytes]

    def records(self, table: str) -> list[dict[str, Any]]:
        lines = self.contents[f"records/{table}.jsonl"].decode().splitlines()
        return [json.loads(line) for line in lines]

    def ids(self, table: str) -> set[str]:
        return {record["id"] for record in self.records(table)}

    @property
    def everything(self) -> str:
        """All the text of the archive."""
        return "\n".join(
            data.decode() for name, data in self.contents.items() if not name.endswith(".pdf")
        )


def content(client: TestClient, api: Api, path: str) -> Any:
    return client.get(f"/api/v1{path}/content", headers=api._headers)


def download(client: TestClient, lab: Lab, path: str) -> Archive:
    requested = lab.admin.post(f"{path}/exports", None, 202)
    assert requested["state"] == "requested"
    work(client)
    one = f"{lab.base}/exports/{requested['id']}"
    export = lab.admin.get(one)
    assert export["state"] == "ready", export
    response = content(client, lab.admin, one)
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/zip"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "private, no-store"
    assert "attachment; filename=" in response.headers["content-disposition"]
    assert len(response.content) == export["size_bytes"]
    assert hashlib.sha256(response.content).hexdigest() == export["sha256"]
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        contents = {name: archive.read(name) for name in archive.namelist()}
    return Archive(export, json.loads(contents["manifest.json"]), contents)


def test_a_workspace_export_has_every_record_and_the_original_files(
    fast: TestClient, owner_engine: Engine, made: FullLab
) -> None:
    lab = made.lab
    archive = download(fast, lab, lab.base)
    in_database = rows_of(owner_engine, lab.workspace_id, "workspace_id")
    for table in EXPORTED_TABLES:
        expected = 1 if table == "workspaces" else in_database[table]
        assert len(archive.records(table)) == expected, table
        assert archive.manifest["counts"][table] == expected, table
    for name, described in archive.manifest["files"].items():
        assert hashlib.sha256(archive.contents[name]).hexdigest() == described["sha256"], name
    papers = {data for name, data in archive.contents.items() if name.startswith("files/")}
    assert papers == {sample_paper(), second_paper()}
    assert archive.manifest["missing_files"] == []
    assert made.idea in archive.everything
    assert made.other_idea in archive.everything
    assert NEXT_DOOR not in archive.everything
    # Every record says who made it, and people.jsonl says who that is.
    names = {person["display_name"] for person in archive.records("people")}
    assert "Exporting Researcher" in names


def test_a_project_export_has_its_records_its_papers_and_nothing_of_another_project(
    fast: TestClient, owner_engine: Engine, made: FullLab
) -> None:
    lab = made.lab
    archive = download(fast, lab, f"{lab.base}/projects/{made.project}")
    assert archive.manifest["scope"] == {
        "kind": "project",
        "workspace_id": str(lab.workspace_id),
        "project_id": made.project,
    }
    # Everything the project owns is there, nothing of the other project is.
    own = rows_of(owner_engine, UUID(made.project), "project_id")
    for table in set(EXPORTED_TABLES) & set(own):
        mine = [r for r in archive.records(table) if r.get("project_id") == made.project]
        assert len(mine) == own[table], table
    assert made.idea in archive.everything
    assert made.other_idea not in archive.everything
    assert made.other_project not in archive.everything
    for record in owned_records(owner_engine, made.other_project):
        assert record not in archive.everything
    assert len(archive.records("papers")) == 2
    assert len(archive.records("human_reviews")) >= 1
    # The other project selected one of the two papers. Its export has only that file.
    other = download(fast, lab, f"{lab.base}/projects/{made.other_project}")
    files = [data for name, data in other.contents.items() if name.startswith("files/")]
    assert files == [sample_paper()]
    assert made.idea not in other.everything
    assert made.project not in other.everything


def test_what_a_project_s_records_point_at_is_in_its_export(
    fast: TestClient, made: FullLab
) -> None:
    """An export that names a span or an entity without having it could not be read."""
    archive = download(fast, made.lab, f"{made.lab.base}/projects/{made.other_project}")
    spans, claims, entities = (
        archive.ids(t) for t in ("source_spans", "claims", "entities")
    )  # fmt: skip
    for table, column, there in (
        ("claim_evidence", "evidence_span_id", spans),
        ("claim_evidence", "claim_id", claims),
        ("result_evidence", "evidence_span_id", spans),
        ("hypothesis_evidence", "claim_id", claims),
        ("hypothesis_evidence", "result_id", archive.ids("results")),
        ("results", "metric_entity_id", entities),
        ("results", "subject_entity_id", entities),
        ("results", "experiment_id", archive.ids("experiments")),
        ("experiments", "condition_set_id", archive.ids("condition_sets")),
        ("source_spans", "paper_version_id", archive.ids("paper_versions")),
        ("paper_versions", "paper_id", archive.ids("papers")),
        ("entities", "merged_into_id", entities),
        ("research_run_citations", "evidence_span_id", spans),
    ):
        named = {r[column] for r in archive.records(table) if r.get(column) is not None}
        assert named <= there, f"{table}.{column}"


def test_an_export_has_no_keys_accounts_or_internal_details(
    fast: TestClient, made: FullLab
) -> None:
    lab = made.lab
    archive = download(fast, lab, lab.base)
    names = {name.removeprefix("records/").removesuffix(".jsonl") for name in archive.contents}
    assert names.isdisjoint(
        {"provider_credentials", "task_model_assignments", "users", "memberships",
         "access_policies", "audit_events", "outbox_events", "organizations"}
    )  # fmt: skip
    for secret in (SEALED_LABEL, f"{lab.slug}-admin", str(lab.tenant_id), "storage_key", "lease_"):
        assert secret not in archive.everything, secret


def test_no_exported_column_can_hold_a_secret_or_a_place_in_the_store() -> None:
    """A column with such a name added to an exported table has to be looked at: leave it out
    in lifecycle_catalog, or add it here with the reason."""
    harmless = {
        # The name of a condition in a paper ("dataset").
        ("conditions", "key"),
        # The two sides of a conflict, put together so that a pair is assessed once.
        ("conflict_assessments", "pair_key"),
        # How many tokens a model used.
        ("extraction_runs", "token_usage"),
        # "lease" is part of "release".
        ("paper_versions", "released_at"),
    }
    words = ("key", "secret", "token", "password", "cipher", "nonce", "storage", "lease", "subject")
    suspicious = {
        (table, column)
        for table in EXPORTED_TABLES
        for column in exported_columns(table)
        if any(word in column for word in words) and not column.startswith("subject_")
    }
    assert suspicious <= harmless
    assert set(PROJECT_SELECTION) == set(EXPORTED_TABLES)


# ------------------------------------------------------------------------------- who
def test_only_people_who_may_export_can_ask_for_see_and_download_one(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    add_user(
        owner_engine, tenant_id=small.tenant_id, organization_id=small.organization_id,
        subject=f"{small.slug}-owner", display_name="Owner", role=Role.WORKSPACE_OWNER,
    )  # fmt: skip
    owner = Api(fast, f"{small.slug}-owner")
    stranger = _lab(fast, owner_engine, "nosy")
    created = small.researcher.post(f"{small.base}/projects", {"name": "A project"})
    project = f"{small.base}/projects/{created['id']}"
    whole = small.admin.post(f"{small.base}/exports", None, 202)["id"]
    part = owner.post(f"{project}/exports", None, 202)["id"]
    work(fast)
    owner.post(f"{small.base}/exports", None, 403)
    for api in (small.researcher, small.reviewer, small.viewer):
        api.post(f"{small.base}/exports", None, 403)
        api.post(f"{project}/exports", None, 403)
        assert api.get(f"{small.base}/exports") == {"items": []}
        # The same for one that does not exist: they do not learn which do.
        for export in (whole, part, uuid4()):
            api.get(f"{small.base}/exports/{export}", 403)
            assert content(fast, api, f"{small.base}/exports/{export}").status_code == 403
    # A workspace owner sees the exports of projects, not the one of the whole workspace.
    assert [e["id"] for e in owner.get(f"{small.base}/exports")["items"]] == [part]
    assert content(fast, owner, f"{small.base}/exports/{part}").status_code == 200
    assert content(fast, owner, f"{small.base}/exports/{whole}").status_code == 403
    listed = small.admin.get(f"{small.base}/exports?project_id={created['id']}")["items"]
    assert [e["id"] for e in listed] == [part]
    # Another tenant finds nothing, under any address, and nobody gets in without signing in.
    for base in (small.base, stranger.base):
        assert content(fast, stranger.admin, f"{base}/exports/{whole}").status_code == 404
        stranger.admin.get(f"{base}/exports/{whole}", 404)
    assert fast.get(f"/api/v1{small.base}/exports/{whole}/content").status_code == 401


def test_every_step_of_an_export_is_in_the_audit_trail(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    export = small.admin.post(f"{small.base}/exports", None, 202)["id"]
    work(fast)
    content(fast, small.admin, f"{small.base}/exports/{export}")
    _expire(owner_engine, export)
    work(fast)
    with owner_engine.connect() as connection:
        events = connection.execute(
            text(
                "SELECT action, actor_kind, actor_id IS NOT NULL AS named, after_summary "
                "FROM audit_events WHERE object_id = :id ORDER BY created_at, id"
            ),
            {"id": export},
        ).all()
    assert [(e.action, e.actor_kind, e.named) for e in events] == [
        ("export.requested", "user", True),
        ("export.completed", "system", False),
        ("export.downloaded", "user", True),
        ("export.expired", "system", False),
    ]
    assert events[1].after_summary["counts"]["workspaces"] == 1


# -------------------------------------------------------------------------- how long
def _expire(engine: Engine, export_id: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            text("UPDATE data_exports SET expires_at = now() - interval '1 second' WHERE id = :id"),
            {"id": export_id},
        )


def test_an_export_expires_and_its_file_is_deleted(
    fast: TestClient, owner_engine: Engine, object_root: Path, small: Lab
) -> None:
    export = small.admin.post(f"{small.base}/exports", None, 202)["id"]
    path = f"{small.base}/exports/{export}"
    assert content(fast, small.admin, path).status_code == 409  # still being prepared
    work(fast)
    ready = small.admin.get(path)
    assert ready["expires_at"] > ready["finished_at"]
    objects = FilesystemBlobStore(object_root)
    file = f"tenants/{small.tenant_id}/workspaces/{small.workspace_id}/exports/{export}.zip"
    assert objects.exists(file)
    _expire(owner_engine, export)
    # Closed from that moment, also when no worker has come by yet.
    assert content(fast, small.admin, path).status_code == 404
    work(fast)
    assert not objects.exists(file)
    assert small.admin.get(path)["state"] == "expired"


def test_one_export_of_a_target_is_prepared_at_a_time(small: Lab, fast: TestClient) -> None:
    small.admin.post(f"{small.base}/exports", None, 202)
    refused = small.admin.post(f"{small.base}/exports", None, 409)
    assert "already being prepared" in refused["detail"]
    work(fast)
    small.admin.post(f"{small.base}/exports", None, 202)


# --------------------------------------------------------------------- when it fails
def _runner(app_engine: Engine, objects: Any, **settings: Any) -> ExportRunner:
    return ExportRunner(
        PostgresUnitOfWorkFactory(app_engine),
        PostgresExportSource(app_engine),
        objects,
        settings=ExportSettings(**{"retry_delay": timedelta(0), **settings}),
    )


def _prepare(app_engine: Engine, lab: Lab, export: str, runner: ExportRunner) -> str:
    with app_engine.begin() as connection:
        as_tenant(connection, lab.tenant_id)
        repository = PostgresLifecycleRepository(connection, lab.tenant_id)
        assert repository.lease_export(UUID(export), "worker", timedelta(minutes=5))
    runner.prepare(lab.tenant_id, UUID(export), "worker")
    state: str = lab.admin.get(f"{lab.base}/exports/{export}")["state"]
    return state


def test_an_export_is_tried_three_times_and_then_says_that_it_failed(
    app_engine: Engine, object_root: Path, small: Lab
) -> None:
    class Unavailable(FilesystemBlobStore):
        def put_file(self, *_: Any) -> None:
            raise UnavailableError("the store does not answer")

    export = small.admin.post(f"{small.base}/exports", None, 202)["id"]
    runner = _runner(app_engine, Unavailable(object_root))
    states = [_prepare(app_engine, small, export, runner) for _ in range(3)]
    assert states == ["requested", "requested", "failed"]
    shown = small.admin.get(f"{small.base}/exports/{export}")
    assert shown["error"] == "UnavailableError: the store does not answer"


def test_an_export_larger_than_the_limit_is_refused_at_once(
    app_engine: Engine, object_root: Path, made: FullLab
) -> None:
    lab = made.lab
    export = lab.admin.post(f"{lab.base}/exports", None, 202)["id"]
    runner = _runner(app_engine, FilesystemBlobStore(object_root), max_bytes=1000)
    assert _prepare(app_engine, lab, export, runner) == "failed"
    assert "larger than this server exports" in lab.admin.get(
        f"{lab.base}/exports/{export}"
    )["error"]  # fmt: skip


def test_a_missing_original_is_counted_and_does_not_stop_the_export(
    fast: TestClient, object_root: Path, app_engine: Engine, owner_engine: Engine
) -> None:
    lab = _lab(fast, owner_engine, "damaged")
    lab.researcher.upload(f"{lab.base}/uploads", sample_paper(), filename="a.pdf")
    with owner_engine.connect() as connection:
        key = connection.execute(
            text("SELECT storage_key FROM document_assets WHERE tenant_id = :t"),
            {"t": lab.tenant_id},
        ).scalar_one()
    FilesystemBlobStore(object_root).delete(key)
    archive = download(fast, lab, lab.base)
    assert archive.export["missing_files"] == 1
    assert archive.manifest["missing_files"][0]["problem"] == "not in the store"


# ---------------------------------------------------------------------------- memory
def test_records_are_read_from_the_database_in_pages(app_engine: Engine, made: FullLab) -> None:
    """While an export reads a table, the rows wait in a cursor on the server and not in the
    memory of the worker."""
    lab = made.lab
    with app_engine.connect() as connection, connection.begin():
        as_tenant(connection, lab.tenant_id)
        repository = PostgresLifecycleRepository(connection, lab.tenant_id)
        [export, *_] = repository.list_exports(lab.workspace_id)
        reader = PostgresExportReader(connection, export)
        rows = dict(reader.records())["source_spans"]
        next(rows)
        cursors = connection.execute(text("SELECT statement FROM pg_cursors")).scalars().all()
        assert any("FROM source_spans" in statement for statement in cursors)


def test_the_transaction_an_export_reads_in_can_write_nothing(
    app_engine: Engine, made: FullLab
) -> None:
    lab = made.lab
    with app_engine.connect() as connection, connection.begin():
        as_tenant(connection, lab.tenant_id)
        [export, *_] = PostgresLifecycleRepository(connection, lab.tenant_id).list_exports(
            lab.workspace_id
        )
    with PostgresExportSource(app_engine).open(export) as reader:
        mode = reader._connection.execute(text("SHOW transaction_read_only")).scalar_one()
        level = reader._connection.execute(text("SHOW transaction_isolation")).scalar_one()
        assert (mode, level) == ("on", "repeatable read")
