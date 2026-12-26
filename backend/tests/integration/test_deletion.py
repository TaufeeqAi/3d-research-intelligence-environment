"""Deleting a project, a workspace and a tenant from end to end (ADR-031, SEC-DP-6).

Each test fills every table, the object store and the search index, deletes one thing and then
looks everywhere for what should be gone, and for what should not. The worker runs in-process
against the test database, the file system and an in-memory index.
"""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.domain.vocabulary import Role
from app.infrastructure.postgres.lifecycle_catalog import CATALOG, ProjectRule
from app.infrastructure.postgres.provisioning import add_user
from tests.integration.conftest import Api, Lab, TestDatabaseSettings, _lab
from tests.integration.lifecycle_lab import (
    FullLab,
    full_lab,
    lifecycle_client,
    owned_records,
    rows_of,
    tables_mentioning,
    work,
)
from tests.support.pdf import sample_paper

# Where a deleted project or workspace may still be named: by its identifier, never by content.
_TRAIL = {"audit_events", "deletion_requests"}


@pytest.fixture(scope="module")
def fast(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Iterator[TestClient]:
    """The API of a deployment without a grace period."""
    yield from lifecycle_client(test_database, object_root)


@pytest.fixture(scope="module")
def bystander(
    fast: TestClient, owner_engine: Engine, app_engine: Engine, object_root: Path
) -> FullLab:
    """Another tenant with the same kind of data. Nothing done to a tenant may touch it."""
    return full_lab(fast, owner_engine, app_engine, object_root, "bystander")


@dataclass(frozen=True)
class Stores:
    """The three places data is in, as somebody with access to all of them sees it."""

    client: TestClient
    engine: Engine
    objects: Path

    def files(self, *parts: object) -> set[str]:
        """Stored objects whose path names every part."""
        return {
            path.relative_to(self.objects).as_posix()
            for path in self.objects.rglob("*")
            if path.is_file()
            and all(str(part) in path.relative_to(self.objects).as_posix() for part in parts)
        }

    def points(self, tenant_id: UUID, workspace_id: UUID | None = None) -> int:
        index = self.client.app.state.search_index  # type: ignore[attr-defined]
        return int(index.count(tenant_id, workspace_id))

    def footprint(self, tenant_id: UUID) -> tuple[dict[str, int], set[str], int]:
        return (
            rows_of(self.engine, tenant_id),
            self.files("tenants", tenant_id),
            self.points(tenant_id),
        )


@pytest.fixture
def stores(fast: TestClient, owner_engine: Engine, object_root: Path) -> Stores:
    return Stores(fast, owner_engine, object_root)


def delete(api: Api, path: str, name: str, expected: int = 202) -> Any:
    return api.post(f"{path}/deletion", {"confirm_name": name}, expected)


def audit(engine: Engine, tenant_id: UUID, action: str) -> list[Any]:
    with engine.connect() as connection:
        return list(
            connection.execute(
                text(
                    "SELECT actor_kind, actor_id, workspace_id, project_id, after_summary "
                    "FROM audit_events WHERE tenant_id = :tenant AND action = :action ORDER BY id"
                ),
                {"tenant": tenant_id, "action": action},
            )
        )


# --------------------------------------------------------------------------- project
def test_deleting_a_project_removes_what_it_owns_and_keeps_the_library(
    fast: TestClient,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
    bystander: FullLab,
    stores: Stores,
) -> None:
    made = full_lab(fast, owner_engine, app_engine, object_root)
    lab, project = made.lab, f"{made.lab.base}/projects/{made.project}"
    # Copies of the project's records: its own export, and one of the whole workspace.
    lab.admin.post(f"{project}/exports", None, 202)
    lab.admin.post(f"{lab.base}/exports", None, 202)
    work(fast)
    assert len(stores.files(lab.workspace_id, "exports")) == 2
    before, papers, points = stores.footprint(lab.tenant_id)
    others_before = rows_of(owner_engine, UUID(made.other_project), "project_id")
    owned = owned_records(owner_engine, made.project)
    untouched = stores.footprint(bystander.lab.tenant_id)

    preview = lab.admin.get(f"{project}/deletion-preview")
    assert preview["name"] == "World models"
    assert preview["kept"] == {"papers": 2}
    assert preview["removed"]["hypotheses"] == 2  # the hypothesis and its experiment proposal
    assert preview["removed"]["claims"] == 3
    assert "papers" not in preview["removed"]
    requested = delete(lab.admin, project, "World models")
    assert requested["state"] == "pending"
    work(fast)

    [done] = lab.viewer.get(f"{lab.base}/deletions")["items"]
    assert (done["state"], done["name"], done["retrying"]) == ("completed", None, False)
    # What was promised, and the outbox events and audit summaries nobody would count.
    assert done["records_removed"] >= preview["total_records"]
    assert done["files_removed"] == 2
    assert done["index_points_removed"] == 0

    assert status_of(lab.viewer, project) is None
    lab.viewer.get(f"{project}/papers", 404)
    assert tables_mentioning(owner_engine, made.idea) == {}
    assert set(tables_mentioning(owner_engine, made.project)) == _TRAIL
    # Nor does a record that names one of the project's by type and identifier stay behind.
    assert set(tables_mentioning(owner_engine, *owned)) <= _TRAIL
    after = rows_of(owner_engine, lab.tenant_id)
    for table, rule in CATALOG.items():
        if rule.project is ProjectRule.SHARED:
            assert after[table] == before[table], table
    assert rows_of(owner_engine, UUID(made.other_project), "project_id") == others_before
    assert stores.files("tenants", lab.tenant_id) == {
        name for name in papers if "/exports/" not in name
    }
    assert stores.points(lab.tenant_id) == points
    # The papers, the other project and the search over them still work.
    other = f"{lab.base}/projects/{made.other_project}"
    assert lab.viewer.post(f"{other}/search", {"query": "FVD"}, 200)["hits"]
    assert stores.footprint(bystander.lab.tenant_id) == untouched

    [event] = audit(owner_engine, lab.tenant_id, "deletion.completed")
    assert event.actor_kind == "system"
    assert str(event.project_id) == made.project
    assert event.after_summary["kind"] == "project"
    assert event.after_summary["counts"]["records"]["hypotheses"] == 1
    [asked] = audit(owner_engine, lab.tenant_id, "deletion.requested")
    assert asked.actor_kind == "user"
    assert asked.after_summary["records"] == preview["total_records"]


# ------------------------------------------------------------------ workspace and tenant
def test_deleting_a_workspace_and_then_the_tenant_leaves_nothing_behind(
    fast: TestClient,
    owner_engine: Engine,
    app_engine: Engine,
    object_root: Path,
    bystander: FullLab,
    stores: Stores,
) -> None:
    made = full_lab(fast, owner_engine, app_engine, object_root)
    lab = made.lab
    second = lab.admin.post(
        "/workspaces", {"organization_id": str(lab.organization_id), "name": "Robotics"}
    )
    second_base = f"/workspaces/{second['id']}"
    kept_paper = lab.researcher.post(
        f"{second_base}/papers", {"title": "A robot paper", "publication_type": "preprint"}
    )
    lab.admin.post(f"{lab.base}/exports", None, 202)
    work(fast)
    kept_before = rows_of(owner_engine, UUID(second["id"]), "workspace_id")
    untouched = stores.footprint(bystander.lab.tenant_id)
    points = stores.points(lab.tenant_id, lab.workspace_id)
    files = stores.files(lab.workspace_id)
    assert points > 0
    assert len(files) > 2

    delete(lab.admin, lab.base, "World models")
    work(fast)

    lab.admin.get(lab.base, 404)
    [done] = lab.admin.get("/deletions")["items"]
    assert (done["state"], done["kind"], done["name"]) == ("completed", "workspace", None)
    assert done["index_points_removed"] == points
    assert done["files_removed"] == len(files)
    assert stores.files("tenants", lab.workspace_id) == set()
    assert stores.points(lab.tenant_id) == 0
    left = {
        table: count
        for table, count in rows_of(owner_engine, lab.workspace_id, "workspace_id").items()
        if count
    }
    assert set(left) == _TRAIL
    assert set(tables_mentioning(owner_engine, str(lab.workspace_id))) == _TRAIL
    assert tables_mentioning(owner_engine, made.idea, made.other_idea) == {}
    # The other workspace of the tenant is as it was.
    assert rows_of(owner_engine, UUID(second["id"]), "workspace_id") == kept_before
    assert lab.viewer.get(f"{second_base}/papers/{kept_paper['id']}")["title"] == "A robot paper"
    assert stores.footprint(bystander.lab.tenant_id) == untouched
    [event] = audit(owner_engine, lab.tenant_id, "deletion.completed")
    assert event.after_summary["counts"]["index_points"] == points


# ------------------------------------------------------------------ asking for a deletion
@pytest.fixture
def small(fast: TestClient, owner_engine: Engine) -> Lab:
    """A tenant with one project and one paper."""
    return _lab(fast, owner_engine, "small")


def status_of(api: Api, project: str) -> str | None:
    """The status of a project in the list of its workspace; None when it is not there."""
    base, _, project_id = project.partition("/projects/")
    listed = {p["id"]: p["status"] for p in api.get(f"{base}/projects")["items"]}
    return listed.get(project_id)


def _project(lab: Lab, name: str = "Side project") -> str:
    created = lab.researcher.post(f"{lab.base}/projects", {"name": name})
    return f"{lab.base}/projects/{created['id']}"


def test_the_name_has_to_be_typed_and_the_server_checks_it(small: Lab) -> None:
    project = _project(small)
    for typed in ("", "side project", "Side  project", "World models"):
        refusal = delete(small.admin, project, typed, 422)
        assert "nothing was deleted" in refusal["detail"] or typed == ""
    small.admin.post(f"{project}/deletion", {}, 422)
    assert small.admin.get(f"{small.base}/deletions") == {"items": []}
    assert status_of(small.admin, project) == "active"
    delete(small.admin, project, " Side project ")


def test_only_administrators_delete_a_workspace_and_workspace_owners_their_projects(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    add_user(
        owner_engine,
        tenant_id=small.tenant_id,
        organization_id=small.organization_id,
        subject=f"{small.slug}-owner",
        display_name="Workspace Owner",
        role=Role.WORKSPACE_OWNER,
    )
    owner = Api(fast, f"{small.slug}-owner")
    project = _project(small)
    for api in (small.researcher, small.reviewer, small.viewer):
        delete(api, project, "Side project", 403)
        delete(api, small.base, "World models", 403)
        api.get(f"{project}/deletion-preview", 403)
        api.get(f"{small.base}/deletion-preview", 403)
    delete(owner, small.base, "World models", 403)
    owner.get(f"{small.base}/deletion-preview", 403)
    request = delete(owner, project, "Side project")
    assert request["can_cancel"]
    # Everybody who works there sees it coming; only some can stop it.
    [seen] = small.viewer.get(f"{small.base}/deletions")["items"]
    assert (seen["id"], seen["can_cancel"]) == (request["id"], False)
    small.researcher.post(f"{small.base}/deletions/{request['id']}/cancel", {}, 403)
    owner.post(f"{small.base}/deletions/{request['id']}/cancel", {}, 200)
    assert owner.get("/deletions") == {"items": []}


def test_another_tenant_sees_and_deletes_nothing(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    stranger = _lab(fast, owner_engine, "stranger")
    project = _project(small)
    delete(stranger.admin, project, "Side project", 404)
    delete(stranger.admin, small.base, "World models", 404)
    stranger.admin.get(f"{small.base}/deletion-preview", 404)
    request = delete(small.admin, project, "Side project")
    stranger.admin.get(f"{small.base}/deletions", 404)
    stranger.admin.post(f"{small.base}/deletions/{request['id']}/cancel", {}, 404)
    stranger.admin.post(f"{stranger.base}/deletions/{request['id']}/cancel", {}, 404)
    assert stranger.admin.get("/deletions") == {"items": []}


def test_a_deletion_can_be_requested_once(small: Lab) -> None:
    project = _project(small)
    delete(small.admin, project, "Side project")
    assert "already waiting" in delete(small.admin, project, "Side project", 409)["detail"]


# ----------------------------------------------------------------------- the grace period
@pytest.fixture
def patient(
    test_database: TestDatabaseSettings, owner_engine: Engine, object_root: Path
) -> Iterator[TestClient]:
    """The API with the default grace period."""
    yield from lifecycle_client(test_database, object_root, deletion_grace_days=7)


def test_nothing_is_removed_in_the_grace_period_and_a_deletion_can_be_called_off(
    patient: TestClient, owner_engine: Engine
) -> None:
    lab = _lab(patient, owner_engine, "patient")
    project = _project(lab)
    assert lab.admin.get(f"{project}/deletion-preview")["grace_seconds"] == 7 * 24 * 3600
    before = rows_of(owner_engine, lab.tenant_id)
    request = delete(lab.admin, project, "Side project")
    work(patient)
    [waiting] = lab.admin.get(f"{lab.base}/deletions")["items"]
    assert (waiting["state"], waiting["name"]) == ("pending", "Side project")
    assert waiting["execute_after"] > waiting["requested_at"]

    # Closed for new work, open for reading.
    assert status_of(lab.viewer, project) == "suspended"
    lab.researcher.post(f"{project}/research-runs", {"question": "Anything?"}, 422)
    lab.paper()  # the workspace itself stays open
    cancelled = lab.admin.post(f"{lab.base}/deletions/{request['id']}/cancel", {}, 200)
    assert cancelled["state"] == "cancelled"
    assert status_of(lab.viewer, project) == "active"
    lab.admin.post(f"{lab.base}/deletions/{request['id']}/cancel", {}, 409)
    work(patient)
    after = rows_of(owner_engine, lab.tenant_id)
    grown = {"audit_events", "outbox_events", "deletion_requests", "papers"}
    assert {t: n for t, n in after.items() if t not in grown} == {
        t: n for t, n in before.items() if t not in grown
    }
    assert [e.actor_kind for e in audit(owner_engine, lab.tenant_id, "deletion.cancelled")] == [
        "user"
    ]
    # Asking again is a new request with a new grace period.
    delete(lab.admin, project, "Side project")


def test_a_suspended_workspace_refuses_uploads_papers_projects_and_questions(
    patient: TestClient, owner_engine: Engine
) -> None:
    lab = _lab(patient, owner_engine, "closing")
    project = _project(lab)
    delete(lab.admin, lab.base, "World models")
    lab.researcher.post(
        f"{lab.base}/papers", {"title": "Late", "publication_type": "preprint"}, 422
    )
    lab.researcher.upload(f"{lab.base}/uploads", sample_paper(), 422, filename="late.pdf")
    lab.researcher.post(f"{lab.base}/projects", {"name": "Late"}, 422)
    lab.researcher.post(f"{project}/research-runs", {"question": "Anything?"}, 422)
    delete(lab.admin, project, "Side project", 422)
    # A last export is what the grace period is for.
    lab.admin.post(f"{lab.base}/exports", None, 202)


# --------------------------------------------------------------- work that is under way
def test_a_deletion_waits_for_work_that_a_worker_still_holds(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    """An event of the workspace is being delivered while the deletion starts. Its worker may
    be about to write to the index, so nothing is removed until its lease is over."""
    small.paper()
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE outbox_events SET lease_owner = 'slow', "
                "lease_expires_at = now() + interval '1 hour' WHERE workspace_id = :workspace"
            ),
            {"workspace": small.workspace_id},
        )
    delete(small.admin, small.base, "World models")
    work(fast)
    [waiting] = small.admin.get("/deletions")["items"]
    assert (waiting["state"], waiting["step"], waiting["retrying"]) == ("running", "stop", False)
    small.admin.get(small.base)
    # Too late to cancel: it has begun.
    small.admin.post(f"{small.base}/deletions/{waiting['id']}/cancel", {}, 409)

    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "UPDATE outbox_events SET lease_expires_at = now() - interval '1 second' "
                "WHERE workspace_id = :workspace"
            ),
            {"workspace": small.workspace_id},
        )
    due(owner_engine, small.tenant_id)
    work(fast)
    [done] = small.admin.get("/deletions")["items"]
    assert done["state"] == "completed"


def test_a_deletion_waits_for_the_worker_of_an_ingestion_it_cancelled(
    fast: TestClient, owner_engine: Engine, small: Lab
) -> None:
    """The worker reads a paper when the workspace is closed. It cannot save its job any more,
    but may still store the file it was writing."""
    small.researcher.upload(f"{small.base}/uploads", sample_paper(), filename="a.pdf")
    lease = text(
        "UPDATE ingestion_jobs SET lease_owner = 'slow', "
        "lease_expires_at = now() + CAST(:left AS interval) WHERE workspace_id = :workspace"
    )
    with owner_engine.begin() as connection:
        connection.execute(lease, {"left": "1 hour", "workspace": small.workspace_id})
    delete(small.admin, small.base, "World models")
    [job] = small.viewer.get(f"{small.base}/ingestion-jobs")["items"]
    assert job["state"] == "CANCELLED"
    work(fast)
    assert small.admin.get("/deletions")["items"][0]["step"] == "stop"
    with owner_engine.begin() as connection:
        connection.execute(lease, {"left": "-1 second", "workspace": small.workspace_id})
    due(owner_engine, small.tenant_id)
    work(fast)
    assert small.admin.get("/deletions")["items"][0]["state"] == "completed"


def due(engine: Engine, tenant_id: UUID, *, expire_leases: bool = False) -> None:
    """Let the time pass until a waiting deletion is looked at again."""
    lease = ", lease_expires_at = now() - interval '1 second'" if expire_leases else ""
    held = " AND lease_owner IS NOT NULL" if expire_leases else ""
    with engine.begin() as connection:
        connection.execute(
            text(
                f"UPDATE deletion_requests SET available_at = now(){lease} "  # noqa: S608
                f"WHERE tenant_id = :tenant{held}"
            ),
            {"tenant": tenant_id},
        )


def test_the_grace_period_ends_at_the_time_that_was_shown(
    patient: TestClient, owner_engine: Engine
) -> None:
    lab = _lab(patient, owner_engine, "clock")
    project = _project(lab)
    delete(lab.admin, project, "Side project")
    with owner_engine.connect() as connection:
        row = connection.execute(
            text("SELECT execute_after - requested_at FROM deletion_requests WHERE tenant_id = :t"),
            {"t": lab.tenant_id},
        ).scalar_one()
    assert row == timedelta(days=7)
