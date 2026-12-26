"""The database's own rules for deletion (ADR-031), probed as the role the application runs as.

Evidence and history refuse DELETE. The one way around that rule is ``purge_rows``, for a request
that is recorded, approved by somebody who may, past its grace period and of the same tenant.
These tests play an attacker who can run any SQL as the application role.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, text
from sqlalchemy.exc import DBAPIError

from app.domain.vocabulary import Role
from app.infrastructure.postgres.lifecycle_catalog import CATALOG, ProjectRule
from app.infrastructure.postgres.metadata import metadata
from app.infrastructure.postgres.provisioning import add_user
from app.infrastructure.postgres.schema import TABLE_SCOPES, Scope
from tests.integration.conftest import Lab, as_tenant


@contextmanager
def refused(*messages: str) -> Iterator[None]:
    """The statement fails, for one of the reasons given and not for another one."""
    with pytest.raises(DBAPIError) as caught:
        yield
    problem = str(caught.value.orig)
    assert any(message in problem for message in messages), problem


@contextmanager
def session(engine: Engine, lab: Lab | None) -> Iterator[Connection]:
    """A transaction as an attacker would hold it; whatever it did is rolled back."""
    with engine.connect() as connection, connection.begin() as transaction:
        if lab is not None:
            as_tenant(connection, lab.tenant_id)
        try:
            yield connection
        finally:
            transaction.rollback()


def user_id(engine: Engine, lab: Lab, name: str = "admin") -> UUID:
    with engine.connect() as connection:
        found: UUID = connection.execute(
            text("SELECT id FROM users WHERE tenant_id = :tenant AND external_subject = :subject"),
            {"tenant": lab.tenant_id, "subject": f"{lab.slug}-{name}"},
        ).scalar_one()
        return found


@dataclass(frozen=True)
class Target:
    """A project with an accepted claim, and somebody who may delete it."""

    lab: Lab
    project_id: UUID
    claim_id: UUID
    admin_id: UUID

    def ask(self, connection: Connection, **changes: Any) -> UUID:
        """Record a deletion request with plain SQL, as the application role."""
        values: dict[str, Any] = {
            "id": uuid4(),
            "tenant_id": self.lab.tenant_id,
            "organization_id": self.lab.organization_id,
            "workspace_id": self.lab.workspace_id,
            "project_id": self.project_id,
            "kind": "project",
            "requested_by": self.admin_id,
            "previous_status": "active",
            "grace": "0 days",
            **changes,
        }
        columns = [name for name in values if name != "grace"]
        connection.execute(
            text(
                f"INSERT INTO deletion_requests ({', '.join(columns)}, execute_after) "  # noqa: S608
                f"VALUES ({', '.join(f':{name}' for name in columns)}, "
                "now() + CAST(:grace AS interval))"
            ),
            values,
        )
        request: UUID = values["id"]
        return request


@pytest.fixture
def target(alpha: Lab, owner_engine: Engine) -> Target:
    project = alpha.researcher.post(f"{alpha.base}/projects", {"name": "Doomed"})
    version = alpha.version(alpha.paper()["id"])
    span = alpha.span(alpha.parse_run(version["id"])["id"])
    claim = alpha.researcher.post(
        f"{alpha.base}/claims",
        {
            "claim_type": "empirical_finding",
            "epistemic_status": "human_asserted",
            "project_id": project["id"],
            "proposition": "Doomed models reach an FVD of 87.5 on robot pushing.",
            "evidence": [{"evidence_span_id": span["id"]}],
        },
    )
    path = f"{alpha.base}/claims/{claim['id']}"
    alpha.reviewer.post(
        f"{path}/evidence/{claim['evidence'][0]['id']}/decision", {"confirmed": True}, 200
    )
    alpha.reviewer.post(f"{path}/reviews", {"to_status": "human_verified"}, 200)
    return Target(alpha, UUID(project["id"]), UUID(claim["id"]), user_id(owner_engine, alpha))


def run_to(connection: Connection, request: UUID, step: str = "rows") -> None:
    """Move a request forward the way the worker does, one step at a time."""
    connection.execute(
        text("UPDATE deletion_requests SET state = 'running', started_at = now() WHERE id = :id"),
        {"id": request},
    )
    steps = ("files", "vectors", "rows", "verify")
    for one in steps[: steps.index(step) + 1]:
        connection.execute(
            text("UPDATE deletion_requests SET step = :step WHERE id = :id"),
            {"step": one, "id": request},
        )


def purge(connection: Connection, request: UUID, limit: int = 10_000) -> dict[str, Any]:
    outcome: dict[str, Any] = connection.execute(
        text("SELECT purge_rows(:request, :limit)"), {"request": request, "limit": limit}
    ).scalar_one()
    return outcome


# ------------------------------------------------------------------ evidence stays
@pytest.mark.parametrize(
    "table", ["source_spans", "claim_versions", "claim_reviews", "audit_events"]
)
def test_the_application_cannot_delete_evidence_with_plain_sql(
    app_engine: Engine, target: Target, table: str
) -> None:
    with (
        session(app_engine, target.lab) as connection,
        refused("the record is immutable", "permission denied"),
    ):
        connection.execute(text(f"DELETE FROM {table}"))  # noqa: S608


def test_the_application_cannot_forge_the_marker_of_a_running_purge(
    app_engine: Engine, target: Target
) -> None:
    """The triggers let a DELETE through when they find a marker. It lives where the application
    role can neither write nor read, and no session setting stands in for it."""
    marker = (
        "INSERT INTO purge_guard.sessions (transaction_id, tenant_id) "
        "VALUES (pg_current_xact_id(), public.app_current_tenant())"
    )
    for statement in (
        marker,
        "SELECT * FROM purge_guard.sessions",
        "UPDATE purge_guard.extra_rules SET predicate = 'true'",
        "SELECT * FROM purge_guard.targets('tenant')",
        "ALTER TABLE source_spans DISABLE TRIGGER ALL",
        "SET session_replication_role = 'replica'",
        "CREATE FUNCTION public.purge_active(text) RETURNS boolean LANGUAGE sql AS 'SELECT true'",
        "CREATE TEMP TABLE sessions (transaction_id xid8)",
    ):
        with (
            session(app_engine, target.lab) as connection,
            refused("permission denied", "must be owner"),
        ):
            connection.execute(text(statement))
    with session(app_engine, target.lab) as connection:
        for name in ("app.purge", "app.purge_request", "purge_guard.active"):
            connection.execute(text("SELECT set_config(:name, 'on', true)"), {"name": name})
        with refused("the record is immutable"):
            connection.execute(text("DELETE FROM source_spans"))


# -------------------------------------------------------------- who and what for
def test_purging_needs_a_recorded_request_that_is_running(
    app_engine: Engine, target: Target
) -> None:
    with session(app_engine, target.lab) as connection, refused("no such deletion request"):
        purge(connection, uuid4())
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        with refused("not at the step that deletes rows"):
            purge(connection, request)
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        connection.execute(
            text(
                "UPDATE deletion_requests SET state = 'cancelled', cancelled_at = now() "
                "WHERE id = :id"
            ),
            {"id": request},
        )
        with refused("not at the step that deletes rows"):
            purge(connection, request)


def test_the_grace_period_cannot_be_skipped(app_engine: Engine, target: Target) -> None:
    start = "UPDATE deletion_requests SET state = 'running', started_at = now() WHERE id = :id"
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection, grace="7 days")
        with refused("the grace period of deletion request"):
            connection.execute(text(start), {"id": request})
    for change in (
        "execute_after = now()",
        "requested_at = now() - interval '30 days'",
        f"project_id = '{uuid4()}'",
        "kind = 'workspace', project_id = NULL",
    ):
        with session(app_engine, target.lab) as connection:
            request = target.ask(connection, grace="7 days")
            with refused("the target and approval of a deletion request cannot change"):
                connection.execute(
                    text(f"UPDATE deletion_requests SET {change} WHERE id = :id"),  # noqa: S608
                    {"id": request},
                )


def test_a_request_dated_back_still_waits_its_grace_period(
    app_engine: Engine, target: Target
) -> None:
    """The caller names both times. The database keeps the length and starts it now."""
    with session(app_engine, target.lab) as connection:
        request = uuid4()
        connection.execute(
            text(
                "INSERT INTO deletion_requests (id, tenant_id, organization_id, workspace_id, "
                "project_id, kind, requested_by, previous_status, requested_at, execute_after) "
                "VALUES (:id, :tenant, :organization, :workspace, :project, 'project', :user, "
                "'active', now() - interval '8 days', now() - interval '1 day')"
            ),
            {
                "id": request,
                "tenant": target.lab.tenant_id,
                "organization": target.lab.organization_id,
                "workspace": target.lab.workspace_id,
                "project": target.project_id,
                "user": target.admin_id,
            },
        )
        waits = connection.execute(
            text("SELECT execute_after - now() FROM deletion_requests WHERE id = :id"),
            {"id": request},
        ).scalar_one()
        assert waits.days == 7


def test_the_steps_of_a_deletion_cannot_be_skipped(app_engine: Engine, target: Target) -> None:
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request, "files")
        with refused("cannot move from step files to rows"):
            connection.execute(
                text("UPDATE deletion_requests SET step = 'rows' WHERE id = :id"), {"id": request}
            )
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request, "rows")
        with refused("still has rows"):
            connection.execute(
                text("UPDATE deletion_requests SET step = 'verify' WHERE id = :id"),
                {"id": request},
            )


def test_a_deletion_cannot_complete_while_a_row_is_left(app_engine: Engine, target: Target) -> None:
    complete = (
        "UPDATE deletion_requests SET state = 'completed', finished_at = now() WHERE id = :id"
    )
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        with refused("has steps left"):
            connection.execute(text(complete), {"id": request})
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        assert purge(connection, request)["finished"]
        connection.execute(
            text("UPDATE deletion_requests SET step = 'verify' WHERE id = :id"), {"id": request}
        )
        # A row that came back: somebody else's code wrote it in the meantime.
        connection.execute(
            text(
                "INSERT INTO projects (id, tenant_id, workspace_id, name) "
                "VALUES (:id, :tenant, :workspace, 'Back')"
            ),
            {
                "id": target.project_id,
                "tenant": target.lab.tenant_id,
                "workspace": target.lab.workspace_id,
            },
        )
        with refused("still has rows"):
            connection.execute(text(complete), {"id": request})


def test_only_people_with_the_permission_can_be_named_as_the_requester(
    app_engine: Engine, owner_engine: Engine, target: Target, beta: Lab
) -> None:
    lab = target.lab
    owner = add_user(
        owner_engine,
        tenant_id=lab.tenant_id,
        organization_id=lab.organization_id,
        subject=f"{lab.slug}-owner",
        display_name="Workspace Owner",
        role=Role.WORKSPACE_OWNER,
    )
    for name in ("researcher", "reviewer", "viewer"):
        with session(app_engine, lab) as connection, refused("may not ask for this deletion"):
            target.ask(connection, requested_by=user_id(owner_engine, lab, name))
    # A workspace owner may delete a project of the workspace, and not the workspace itself.
    with session(app_engine, lab) as connection:
        target.ask(connection, requested_by=owner)
    with session(app_engine, lab) as connection, refused("may not ask for this deletion"):
        target.ask(connection, requested_by=owner, kind="workspace", project_id=None)
    # Neither somebody from another tenant nor nobody at all.
    with session(app_engine, lab) as connection, refused("may not ask for this deletion"):
        target.ask(connection, requested_by=user_id(owner_engine, beta))
    with (
        session(app_engine, lab) as connection,
        refused("may not ask for this deletion", "user_request_has_user"),
    ):
        target.ask(connection, requested_by=None)
    # A project that is not in the workspace.
    with session(app_engine, lab) as connection, refused("may not ask for this deletion"):
        target.ask(connection, project_id=uuid4())


def test_the_application_cannot_ask_for_a_tenant_to_be_deleted(
    app_engine: Engine, target: Target
) -> None:
    everything = {
        "kind": "tenant", "organization_id": None, "workspace_id": None, "project_id": None,
    }  # fmt: skip
    for changes in (
        everything,
        everything | {"origin": "operator", "requested_by": None},
        {"origin": "operator", "requested_by": None},
        {"origin": "reapply", "requested_by": None},
    ):
        with (
            session(app_engine, target.lab) as connection,
            refused("may not ask for this deletion"),
        ):
            target.ask(connection, **changes)


def test_the_application_cannot_call_off_what_an_operator_asked_for(
    app_engine: Engine, owner_engine: Engine, target: Target
) -> None:
    cancel = text(
        "UPDATE deletion_requests SET state = 'cancelled', cancelled_at = now() WHERE id = :id"
    )
    with session(owner_engine, target.lab) as connection:
        request = target.ask(
            connection, kind="tenant", organization_id=None, workspace_id=None, project_id=None,
            origin="operator", requested_by=None, grace="7 days",
        )  # fmt: skip
        with connection.begin_nested() as attempt:
            # The same transaction with the rights of the application.
            connection.execute(text(f"SET LOCAL ROLE {app_engine.url.username}"))
            with refused("can be cancelled by an operator only"):
                connection.execute(cancel, {"id": request})
            attempt.rollback()
        assert connection.execute(cancel, {"id": request}).rowcount == 1


def test_one_tenant_cannot_purge_or_ask_for_another(
    app_engine: Engine, target: Target, beta: Lab
) -> None:
    with session(app_engine, beta) as connection, refused("row-level security"):
        target.ask(connection)
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        # The request runs. A session of another tenant cannot use it, nor one of none.
        as_tenant(connection, beta.tenant_id)
        with refused("no such deletion request"):
            purge(connection, request)
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        connection.execute(text("SELECT set_config('app.tenant_id', '', true)"))
        with refused("no such deletion request"):
            purge(connection, request)
    with session(app_engine, None) as connection, refused("needs a tenant"):
        connection.execute(text("SELECT * FROM deletion_preview('tenant', NULL, NULL)"))


def test_a_preview_counts_the_caller_s_own_tenant_only(
    app_engine: Engine, target: Target, beta: Lab
) -> None:
    count = text(
        "SELECT coalesce(sum(row_count), 0) FROM deletion_preview('workspace', :workspace, NULL)"
    )
    workspace = {"workspace": target.lab.workspace_id}
    with session(app_engine, target.lab) as connection:
        assert connection.execute(count, workspace).scalar_one() > 0
    with session(app_engine, beta) as connection:
        assert connection.execute(count, workspace).scalar_one() == 0


def test_the_runtime_role_can_call_what_it_needs_and_nobody_else_anything(
    app_engine: Engine, owner_engine: Engine
) -> None:
    """Every function of this part of the schema, by who may execute it and whose rights it has.
    A function with the owner's rights is a door past row-level security: there are six."""
    ours = (
        "purge_active", "deletion_preview", "purge_remaining", "purge_rows",
        "suspend_deletion_target", "deletion_request_allowed", "claim_lifecycle_work",
        "purge_audit_events", "enforce_deletion_request", "protect_audit_event",
        "refuse_suspended_scope", "forbid_delete",
    )  # fmt: skip
    with app_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT proname, prosecdef, has_function_privilege(oid, 'EXECUTE') AS mine, "
                "EXISTS (SELECT 1 FROM aclexplode(coalesce(proacl, acldefault('f', proowner))) a "
                "        WHERE a.grantee = 0) AS everyone "
                "FROM pg_proc WHERE pronamespace = 'public'::regnamespace AND proname = ANY(:ours)"
            ),
            {"ours": list(ours)},
        ).all()
        rights = connection.execute(
            text(
                "SELECT t.name, array_agg(p.privilege ORDER BY p.privilege) AS held "
                "FROM unnest(ARRAY['deletion_requests', 'data_exports']) AS t(name) CROSS JOIN "
                "unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE']) AS p(privilege) "
                "WHERE has_table_privilege(t.name, p.privilege) GROUP BY t.name"
            )
        ).all()
    assert {row.proname for row in rows} == set(ours)
    assert not any(row.everyone for row in rows)
    assert {row.proname for row in rows if row.mine} == set(ours[:7])
    assert {row.proname for row in rows if row.prosecdef} == {
        "purge_active", "deletion_preview", "purge_rows", "suspend_deletion_target",
        "claim_lifecycle_work", "protect_audit_event",
    }  # fmt: skip
    allowed = ["INSERT", "SELECT", "UPDATE"]
    assert {row.name: row.held for row in rights} == {
        "deletion_requests": allowed, "data_exports": allowed,
    }  # fmt: skip


def test_only_the_target_of_a_running_deletion_can_be_closed_by_it(
    app_engine: Engine, target: Target, beta: Lab
) -> None:
    close = text("SELECT suspend_deletion_target(:id)")
    status = text("SELECT status FROM projects WHERE id = :id")
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        with refused("no such running deletion"), connection.begin_nested():
            connection.execute(close, {"id": request})
        run_to(connection, request, "files")
        connection.execute(close, {"id": request})
        assert connection.execute(status, {"id": target.project_id}).scalar_one() == "suspended"
        as_tenant(connection, beta.tenant_id)
        with refused("no such running deletion"):
            connection.execute(close, {"id": request})


def test_nobody_learns_whether_a_workspace_of_another_tenant_is_closed(
    app_engine: Engine, owner_engine: Engine, target: Target, beta: Lab
) -> None:
    """The check that a closed workspace takes no new work runs before the policy. It must give
    the same answer for another tenant's workspace whether that is open or closed."""
    lab, messages = target.lab, []
    for status in ("active", "suspended"):
        with session(owner_engine, lab) as connection:
            connection.execute(
                text("UPDATE workspaces SET status = :status WHERE id = :id"),
                {"status": status, "id": lab.workspace_id},
            )
            connection.execute(text(f"SET LOCAL ROLE {app_engine.url.username}"))
            as_tenant(connection, beta.tenant_id)
            with pytest.raises(DBAPIError) as raised:
                connection.execute(
                    text(
                        "INSERT INTO papers (tenant_id, workspace_id, title) "
                        "VALUES (:tenant, :workspace, 'Planted')"
                    ),
                    {"tenant": lab.tenant_id, "workspace": lab.workspace_id},
                )
            messages.append(str(raised.value.orig))
    assert messages[0] == messages[1]
    assert "row-level security" in messages[0]


# ------------------------------------------------------------ the opening is narrow
def test_a_purge_deletes_the_rows_of_its_target_and_nothing_else(
    app_engine: Engine, target: Target, beta: Lab
) -> None:
    other = target.lab.accepted_claim()
    beta.accepted_claim()
    with session(app_engine, target.lab) as connection:
        spans = connection.execute(text("SELECT count(*) FROM source_spans")).scalar_one()
        request = target.ask(connection)
        run_to(connection, request)
        outcome = purge(connection, request)
        assert outcome["finished"]
        assert outcome["deleted"]["claims"] == 1
        assert outcome["deleted"]["projects"] == 1
        claims = connection.execute(text("SELECT id FROM claims")).scalars().all()
        assert claims == [UUID(other["id"])]
        assert connection.execute(text("SELECT count(*) FROM source_spans")).scalar_one() == spans
        connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_a_purge_leaves_no_door_open_behind_it(app_engine: Engine, target: Target) -> None:
    """After purge_rows returns, or fails, plain SQL in the same transaction is refused again."""
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        purge(connection, request)
        with refused("the record is immutable"):
            connection.execute(text("DELETE FROM source_spans"))
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        with refused("the limit must be positive"), connection.begin_nested():
            purge(connection, request, limit=0)
        with refused("the record is immutable"):
            connection.execute(text("DELETE FROM source_spans"))


def test_a_purge_does_not_excuse_other_changes_of_its_transaction(
    app_engine: Engine, target: Target
) -> None:
    """The check that an accepted claim keeps its evidence runs at commit. Taking the evidence
    of a claim outside the target away, and purging in the same transaction, must not lose it."""
    other = target.lab.accepted_claim()
    with session(app_engine, target.lab) as connection:
        connection.execute(
            text("DELETE FROM claim_evidence WHERE claim_id = :claim"), {"claim": other["id"]}
        )
        request = target.ask(connection)
        run_to(connection, request)
        assert purge(connection, request)["finished"]
        with refused("invariant I1"):
            connection.execute(text("SET CONSTRAINTS ALL IMMEDIATE"))


def test_a_small_limit_purges_in_parts_and_says_when_it_is_done(
    app_engine: Engine, target: Target
) -> None:
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        run_to(connection, request)
        rounds = 1
        while not purge(connection, request, limit=1)["finished"]:
            rounds += 1
            assert rounds < 100
        assert rounds > 3
        left = connection.execute(
            text("SELECT purge_remaining(:request)"), {"request": request}
        ).scalar_one()
        assert left == {}


# ----------------------------------------------------------- the trail of a deletion
def test_a_request_is_never_deleted_and_an_ended_one_never_changes(
    app_engine: Engine, owner_engine: Engine, target: Target
) -> None:
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        # The application has no right to delete one, and the owner of the tables, who has
        # every right, is stopped by the trigger.
        with refused("permission denied"):
            connection.execute(text("DELETE FROM deletion_requests"))
    with session(owner_engine, target.lab) as connection:
        request = target.ask(connection)
        with refused("never deleted"):
            connection.execute(
                text("DELETE FROM deletion_requests WHERE id = :id"), {"id": request}
            )
    with session(app_engine, target.lab) as connection:
        request = target.ask(connection)
        connection.execute(
            text(
                "UPDATE deletion_requests SET state = 'cancelled', cancelled_at = now() "
                "WHERE id = :id"
            ),
            {"id": request},
        )
        with refused("is cancelled and cannot change"):
            connection.execute(
                text(
                    "UPDATE deletion_requests SET state = 'running', cancelled_at = NULL "
                    "WHERE id = :id"
                ),
                {"id": request},
            )


def test_audit_events_can_neither_be_erased_nor_cleared_by_the_application(
    app_engine: Engine, owner_engine: Engine, target: Target
) -> None:
    for statement in (
        "DELETE FROM audit_events",
        "UPDATE audit_events SET after_summary = NULL, before_summary = NULL",
        "SELECT * FROM purge_audit_events(now() - interval '1 year', 100)",
    ):
        with (
            session(app_engine, target.lab) as connection,
            refused("the record is immutable", "permission denied"),
        ):
            connection.execute(text(statement))
    # Not even the operator can remove the recent past.
    with (
        session(owner_engine, None) as connection,
        refused("audit events of the last 90 days are always kept"),
    ):
        connection.execute(text("SELECT * FROM purge_audit_events(now(), 100)"))


# ------------------------------------------------------------------ nothing forgotten
def _targets(connection: Connection, kind: str) -> dict[str, str]:
    rows = connection.execute(
        text("SELECT target, predicate FROM purge_guard.targets(:kind)"), {"kind": kind}
    )
    return {row.target: row.predicate for row in rows}


def _tenant_tables(connection: Connection) -> set[str]:
    return set(
        connection.execute(
            text(
                "SELECT c.table_name FROM information_schema.columns c "
                "JOIN information_schema.tables t USING (table_schema, table_name) "
                "WHERE c.table_schema = 'public' AND c.column_name = 'tenant_id' "
                "AND t.table_type = 'BASE TABLE'"
            )
        ).scalars()
    )


def test_every_tenant_owned_table_says_what_a_deletion_and_an_export_do_with_it(
    owner_engine: Engine,
) -> None:
    """If this fails, a table was added: give it an entry in lifecycle_catalog.CATALOG, and
    read ADR-031 on whether its rows belong to a project."""
    in_code = {name for name, scope in TABLE_SCOPES.items() if scope is not Scope.GLOBAL}
    assert set(CATALOG) == in_code - {"tenants"}
    with owner_engine.connect() as connection:
        assert set(CATALOG) == _tenant_tables(connection)


def test_a_table_without_an_entry_is_noticed_and_deleted_all_the_same(
    owner_engine: Engine,
) -> None:
    with session(owner_engine, None) as connection:
        connection.execute(
            text(
                "CREATE TABLE surprise (id uuid PRIMARY KEY, tenant_id uuid REFERENCES tenants, "
                "workspace_id uuid, project_id uuid)"
            )
        )
        assert _tenant_tables(connection) - set(CATALOG) == {"surprise"}
        for kind in ("tenant", "workspace", "project"):
            assert "surprise" in _targets(connection, kind)


def test_the_database_deletes_exactly_what_the_catalogue_promises(owner_engine: Engine) -> None:
    with owner_engine.connect() as connection:
        tenant = _targets(connection, "tenant")
        assert set(tenant) == set(CATALOG) - {"deletion_requests"} | {"tenants"}
        workspace = _targets(connection, "workspace")
        scoped = {
            name for name in CATALOG if name in metadata.tables
            and "workspace_id" in metadata.tables[name].c
        }  # fmt: skip
        named_inside = {"workspaces", "evaluation_runs"}
        assert set(workspace) == scoped - {"audit_events", "deletion_requests"} | named_inside
        project = _targets(connection, "project")
        removed = {
            name for name, rule in CATALOG.items()
            if rule.project in {ProjectRule.OWNED, ProjectRule.PART}
        }  # fmt: skip
        assert set(project) == removed


# A set of conditions belongs to a paper or to the plan of a project. Papers' results and
# experiments get a set of their own when they are extracted; nothing gives them a project's.
_NEVER_ACROSS = {("experiments", "condition_sets"), ("results", "condition_sets")}


def test_no_row_that_stays_can_point_at_a_row_that_goes(owner_engine: Engine) -> None:
    """A table with a foreign key into the project-owned tables must go with the project, or
    the deletion would fail on it. A new one needs a rule in purge_guard.extra_rules."""
    with owner_engine.connect() as connection:
        references = connection.execute(
            text(
                "SELECT source.relname AS source, needed.relname AS needed "
                "FROM pg_constraint k JOIN pg_class source ON source.oid = k.conrelid "
                "JOIN pg_class needed ON needed.oid = k.confrelid "
                "WHERE k.contype = 'f' AND k.connamespace = 'public'::regnamespace"
            )
        ).all()
        for kind in ("project", "workspace"):
            targets = _targets(connection, kind)
            dangling = {
                (row.source, row.needed)
                for row in references
                if row.needed in targets and row.source not in targets
            }
            assert dangling == (_NEVER_ACROSS if kind == "project" else set()), kind


# ------------------------------------------------------------------ suspended means closed
def test_a_suspended_project_takes_no_new_work_whatever_the_code_asks(
    app_engine: Engine, target: Target
) -> None:
    lab = target.lab
    row = {
        "id": uuid4(), "tenant": lab.tenant_id, "workspace": lab.workspace_id,
        "project": target.project_id,
    }  # fmt: skip
    new_question = text(
        "INSERT INTO retrieval_runs (id, tenant_id, workspace_id, project_id, status) "
        "VALUES (:id, :tenant, :workspace, :project, 'running')"
    )
    with session(app_engine, lab) as connection:
        connection.execute(
            text("UPDATE projects SET status = 'suspended' WHERE id = :project"), row
        )
        with refused("this project is suspended"):
            connection.execute(new_question, row)
    with session(app_engine, lab) as connection:
        connection.execute(
            text("UPDATE workspaces SET status = 'suspended' WHERE id = :workspace"), row
        )
        with refused("this workspace is suspended"):
            connection.execute(
                text(
                    "INSERT INTO papers (tenant_id, workspace_id, title, publication_type) "
                    "VALUES (:tenant, :workspace, 'Late', 'preprint')"
                ),
                row,
            )
