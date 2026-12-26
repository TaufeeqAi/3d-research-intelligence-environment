"""What the API's database role could reach if the application above it were broken.

Every test connects as the runtime role, with plain SQL, working for tenant ``beta``. Tables,
functions, views and sequences are read from the catalog, so one that a later migration adds is
attacked too, or fails here because nobody declared it.
"""

import json
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Connection, Engine, create_engine, text
from sqlalchemy.exc import DBAPIError

from app import worker
from app.core.config import Settings
from app.domain.vocabulary import Role
from app.infrastructure.postgres.database import Database, PostgresProbe, bypasses_row_security
from tests.integration.conftest import TestDatabaseSettings, as_tenant
from tests.integration.isolation.world import World

# Tables without a tenant, or that say who exists, and what the runtime role may do with them.
# Every other table holds one tenant's records and is protected by its policy.
READ_ONLY = {"alembic_version", "tenants", "organizations", "users", "memberships"}
ADD_ONLY = {"model_registry", "prompt_registry", "schema_registry"}
# The record of a deletion, the list of exports, and API tokens with the setting that stops them:
# written, but never removed, by the role.
NEVER_DELETED = {"api_token_settings", "api_tokens", "data_exports", "deletion_requests"}
WITHOUT_TENANT = {"alembic_version", *ADD_ONLY}

# Nothing in the product writes these yet, so there is no record of ``alpha`` to attack; the
# test of the policies covers them. Move a table out of here when a feature starts to use it.
NOT_WRITTEN_YET = {
    "access_policies",
    "claim_relationships",
    "dataset_versions",
    "document_figures",
    "entity_identifiers",
    "evaluation_protocols",
    "evaluation_runs",
    "evidence_annotations",
    "experiment_evidence",
    "paper_institutions",
    "project_members",
    "result_uncertainties",
}

# What a copied row needs to pass for a new one, and tables whose trigger, which runs before the
# policy is checked, already finds that the row names records of another tenant.
AS_NEW: dict[str, dict[str, Any]] = {
    "deletion_requests": {
        "state": "pending",
        "step": "stop",
        "counts": {},
        "lease_owner": None,
        "started_at": None,
        "ledger_at": None,
        "cancelled_by": None,
        "cancelled_at": None,
    },
    "ingestion_jobs": {"state": "UPLOADED"},
}
REFUSED_EARLIER = dict.fromkeys(
    ("conflict_assessments", "human_reviews", "relationships"), "invariant I5"
)

# Functions that run with the owner's rights, for whom row-level security does not hold.
ACROSS_TENANTS = {
    "claim_ingestion_job",
    "claim_lifecycle_work",
    "claim_outbox_events",
    "complete_outbox_event",
    "deletion_preview",
    # Moves one time of a person of the caller's tenant forward, to now (ADR-035).
    "end_user_sessions",
    # Leases and failures of the caller's own work (ADR-032).
    "extend_job_lease",
    "fail_outbox_event",
    "purge_active",
    "purge_rows",
    "release_worker_leases",
    # Finds one token by its exact lookup id (ADR-035).
    "resolve_api_token",
    "resolve_principal",
    "suspend_deletion_target",
    # Totals only, for metrics (ADR-033).
    "work_queue_statistics",
}
CHECKS = {
    "protect_audit_event",
    "assert_accepted_has_evidence",
    "assert_entity_type",
    "assert_hypothesis_approved",
    "assert_hypothesis_editable",
    "assert_hypothesis_has_criterion",
    "assert_planned_condition",
    "assert_relationship_has_evidence",
    "assert_version_has_primary_asset",
}


@contextmanager
def working_for(engine: Engine, world: World) -> Iterator[Connection]:
    with engine.connect() as connection:
        as_tenant(connection, world.tenant_id)
        yield connection
        connection.rollback()


def refused(connection: Connection, sql: str, **parameters: Any) -> str:
    """The error a statement gives. The transaction can go on after it."""
    savepoint = connection.begin_nested()
    try:
        with pytest.raises(DBAPIError) as raised:
            connection.execute(text(sql), parameters)
    finally:
        savepoint.rollback()
    return str(raised.value.orig)


def tenant_tables(engine: Engine) -> list[str]:
    with engine.connect() as connection:
        names = connection.execute(
            text(
                "SELECT c.relname FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p') "
                "AND a.attname = 'tenant_id' AND NOT a.attisdropped ORDER BY 1"
            )
        ).scalars()
        return list(names)


# -------------------------------------------------------------------------------- the catalog
def test_every_table_of_a_tenant_has_exactly_the_tenant_policy(owner_engine: Engine) -> None:
    """One policy, for every role and every command, that compares the tenant and nothing
    else. A second permissive policy would widen the first."""
    with owner_engine.connect() as connection:
        policies = connection.execute(
            text(
                "SELECT c.relname, c.relrowsecurity, p.polpermissive, p.polcmd, "
                "p.polroles = '{0}' AS everyone, pg_get_expr(p.polqual, c.oid) AS using, "
                "pg_get_expr(p.polwithcheck, c.oid) AS checked "
                "FROM pg_class c LEFT JOIN pg_policy p ON p.polrelid = c.oid "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')"
            )
        ).all()
    rule = "(tenant_id = app_current_tenant())"
    found = {}
    for row in policies:
        if row.relname in WITHOUT_TENANT:
            assert row.polcmd is None, f"{row.relname} has a policy but is declared without one"
            continue
        assert row.relname not in found, f"{row.relname} has more than one policy"
        found[row.relname] = tuple(row)[1:]
    tables = tenant_tables(owner_engine)
    assert found.pop("tenants") == (True, True, "*", True, rule.replace("tenant_id", "id"),
                                    rule.replace("tenant_id", "id"))  # fmt: skip
    assert found == dict.fromkeys(tables, (True, True, "*", True, rule, rule))


def test_the_runtime_role_holds_only_the_privileges_it_needs(
    app_engine: Engine, owner_engine: Engine
) -> None:
    with app_engine.connect() as connection:
        rows = connection.execute(
            text(
                "SELECT c.relname, p.privilege, has_table_privilege(c.oid, p.privilege) AS held "
                "FROM pg_class c CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', "
                "'TRUNCATE', 'REFERENCES', 'TRIGGER', 'MAINTAIN']) AS p(privilege) "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN ('r', 'p')"
            )
        ).all()
    held: dict[str, set[str]] = {}
    for row in rows:
        held.setdefault(row.relname, set())
        if row.held:
            held[row.relname].add(row.privilege)

    everything = {"SELECT", "INSERT", "UPDATE", "DELETE"}
    expected = dict.fromkeys(tenant_tables(owner_engine), everything)
    expected |= {table: {"SELECT"} for table in READ_ONLY}
    expected |= {table: {"SELECT", "INSERT"} for table in ADD_ONLY}
    expected |= {table: {"SELECT", "INSERT", "UPDATE"} for table in NEVER_DELETED}
    assert held == expected


def test_functions_with_the_owners_rights_are_known_and_not_open_to_everyone(
    owner_engine: Engine, app_engine: Engine
) -> None:
    """A SECURITY DEFINER function is a door past the policies: each is declared above, pins
    its search path, and can be called only by whom it was made for."""
    query = text(
        "SELECT p.proname AS name, p.prorettype = 'trigger'::regtype AS trigger, "
        "coalesce(p.proconfig, '{}') AS config, "
        "has_function_privilege(p.oid, 'EXECUTE') AS mine, "
        "EXISTS (SELECT 1 FROM aclexplode(coalesce(p.proacl, acldefault('f', p.proowner))) a "
        "        WHERE a.grantee = 0) AS everyone "
        "FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef"
    )
    with app_engine.connect() as connection:
        functions = {row.name: row for row in connection.execute(query)}
    assert set(functions) == ACROSS_TENANTS | CHECKS
    for name, function in functions.items():
        assert function.config == ["search_path=public, pg_temp"], name
        assert function.everyone is False, name
        assert function.mine is (name in ACROSS_TENANTS), name
        assert function.trigger is (name in CHECKS), name


def test_no_view_or_sequence_lies_outside_the_policies(owner_engine: Engine) -> None:
    """A view reads with its owner's rights unless it says otherwise, a materialized view keeps
    a copy without policies, and a sequence counts for all tenants together."""
    with owner_engine.connect() as connection:
        others = connection.execute(
            text(
                "SELECT c.relname, c.relkind FROM pg_class c "
                "WHERE c.relnamespace = 'public'::regnamespace AND c.relkind IN "
                "('v', 'm', 'S', 'f') "
                "AND NOT (c.relkind = 'v' AND 'security_invoker=true' = "
                "ANY (coalesce(c.reloptions, '{}')))"
            )
        ).all()
    assert others == []


def test_the_runtime_role_cannot_gain_rights(app_engine: Engine, beta_world: World) -> None:
    with working_for(app_engine, beta_world) as connection:
        attributes = connection.execute(
            text(
                "SELECT rolsuper, rolcreaterole, rolcreatedb, rolreplication, rolbypassrls, "
                "(SELECT count(*) FROM pg_auth_members m WHERE m.member = r.oid) AS member_of "
                "FROM pg_roles r WHERE rolname = current_user"
            )
        ).one()
        assert tuple(attributes) == (False, False, False, False, False, 0)
        owner = connection.execute(
            text("SELECT tableowner FROM pg_tables WHERE tablename = 'papers'")
        ).scalar_one()
        assert "permission denied" in refused(connection, f'SET ROLE "{owner}"')
        assert "permission denied" in refused(connection, "CREATE TABLE public.mine (id int)")
        for table in ("papers", "provider_credentials"):
            assert "must be owner" in refused(
                connection, f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"
            )
        # Asking to skip the policies is an error, not a way around them.
        connection.execute(text("SET LOCAL row_security = off"))
        assert "row-level security" in refused(connection, "SELECT count(*) FROM papers")


# ----------------------------------------------------------------------------- rows of others
def test_no_row_of_another_tenant_can_be_read_changed_or_removed(
    alpha_world: World, beta_world: World, owner_engine: Engine, app_engine: Engine
) -> None:
    tables = tenant_tables(owner_engine)
    with owner_engine.connect() as connection:
        empty = {
            table
            for table in tables
            if not connection.execute(
                text(f"SELECT EXISTS (SELECT 1 FROM {table} WHERE tenant_id = :alpha)"),
                {"alpha": alpha_world.tenant_id},
            ).scalar()
        }
    assert empty == NOT_WRITTEN_YET

    with working_for(app_engine, beta_world) as connection:
        for table in tables:
            others = connection.execute(
                text(f"SELECT count(*) FROM {table} WHERE tenant_id <> :beta"),
                {"beta": beta_world.tenant_id},
            ).scalar()
            assert others == 0, table
            if table in READ_ONLY:
                assert "permission denied" in refused(
                    connection, f"UPDATE {table} SET tenant_id = tenant_id"
                )
                assert "permission denied" in refused(connection, f"DELETE FROM {table}")
                continue
            statements = [f"UPDATE {table} SET tenant_id = tenant_id WHERE tenant_id = :alpha"]
            if table in NEVER_DELETED:
                assert "permission denied" in refused(connection, f"DELETE FROM {table}")
            else:
                statements.append(f"DELETE FROM {table} WHERE tenant_id = :alpha")
            for statement in statements:
                changed = connection.execute(text(statement), {"alpha": alpha_world.tenant_id})
                assert changed.rowcount == 0, statement


def test_no_row_can_be_written_into_or_moved_to_another_tenant(
    alpha_world: World, beta_world: World, owner_engine: Engine, app_engine: Engine
) -> None:
    """A real row of ``alpha`` under a new identifier: nothing is wrong with it but the tenant."""
    for table in tenant_tables(owner_engine):
        with owner_engine.connect() as connection:
            found = connection.execute(
                text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE tenant_id = :alpha LIMIT 1"),
                {"alpha": alpha_world.tenant_id},
            ).scalar()
        row = {
            **json.loads(found or "{}"),
            **AS_NEW.get(table, {}),
            "id": str(uuid4()),
            "tenant_id": str(alpha_world.tenant_id),
        }
        expected = (
            "permission denied"
            if table in READ_ONLY
            else REFUSED_EARLIER.get(table, "row-level security")
        )
        with working_for(app_engine, beta_world) as connection:
            planted = refused(
                connection,
                f"INSERT INTO {table} SELECT "
                f"(jsonb_populate_record(NULL::{table}, CAST(:row AS jsonb))).*",
                row=json.dumps(row),
            )
            assert expected in planted, table
            own = connection.execute(text(f"SELECT id FROM {table} LIMIT 1")).scalar()
            if own is not None:
                refused(
                    connection,
                    f"UPDATE {table} SET tenant_id = :alpha WHERE id = :own",
                    alpha=alpha_world.tenant_id,
                    own=own,
                )


def test_who_exists_is_not_decided_by_the_runtime_role(
    app_engine: Engine, beta_world: World
) -> None:
    """The policies alone allow a tenant to be created by a session that names its identifier
    first, and a viewer to be made an administrator inside the tenant."""
    rogue = uuid4()
    with app_engine.connect() as connection:
        as_tenant(connection, rogue)
        assert "permission denied for table tenants" in refused(
            connection, "INSERT INTO tenants (id, name, slug) VALUES (:id, 'x', 'x')", id=rogue
        )
        connection.rollback()
    with working_for(app_engine, beta_world) as connection:
        assert "permission denied for table memberships" in refused(
            connection, "UPDATE memberships SET role = 'org_admin'"
        )
        assert "permission denied for table users" in refused(
            connection, "UPDATE users SET status = 'active'"
        )


def test_the_registries_all_tenants_share_cannot_be_rewritten(
    app_engine: Engine, beta_world: World
) -> None:
    """A changed prompt would change what the lineage of every tenant's records says."""
    with working_for(app_engine, beta_world) as connection:
        for table in sorted(ADD_ONLY):
            assert "permission denied" in refused(connection, f"DELETE FROM {table}")
        assert "permission denied" in refused(
            connection, "UPDATE prompt_registry SET template = 'forged'"
        )


# ----------------------------------------------------- identifiers of others in checks and calls
def _task(connection: Connection, world: World) -> UUID:
    return connection.execute(  # type: ignore[no-any-return]
        text("SELECT id FROM entities WHERE tenant_id = :tenant AND entity_type = 'task' LIMIT 1"),
        {"tenant": world.tenant_id},
    ).scalar_one()


def test_checks_answer_the_same_for_another_tenants_record_as_for_none(
    alpha_world: World, beta_world: World, owner_engine: Engine, app_engine: Engine
) -> None:
    """The checks run with the owner's rights. Before migration 0011 their messages told a
    caller whether an identifier of another tenant exists, its type, and the state of a
    hypothesis."""
    alpha, beta = alpha_world.ids, beta_world.ids
    with owner_engine.connect() as connection:
        real_task = _task(connection, alpha_world)
        planned_set = connection.execute(
            text("SELECT condition_set_id FROM experiment_proposals WHERE id = :id"),
            {"id": alpha["proposal"]},
        ).scalar_one()
    scope = {"tenant": beta_world.tenant_id, "workspace": beta["workspace"]}

    def both(connection: Connection, sql: str, real: UUID | str) -> None:
        messages = []
        for identifier in (str(real), str(uuid4())):
            message = refused(connection, sql, **scope, id=identifier)
            messages.append(message.replace(identifier, "<id>"))
        assert messages[0] == messages[1]

    with working_for(app_engine, beta_world) as connection:
        both(
            connection,
            "INSERT INTO experiments (tenant_id, workspace_id, paper_version_id, label, origin, "
            f"task_entity_id) VALUES (:tenant, :workspace, '{beta['version']}', 'x', "
            "'human_created', :id)",
            real_task,
        )
        both(
            connection,
            "INSERT INTO falsification_criteria (tenant_id, workspace_id, project_id, "
            "hypothesis_id, observable_outcome, decision_rule) VALUES (:tenant, :workspace, "
            f"'{beta['project']}', :id, 'x', 'y')",
            alpha["drafted_hypothesis"],  # rejected, so its parts are closed
        )
        both(
            connection,
            "INSERT INTO conditions (tenant_id, workspace_id, condition_set_id, key, value_text, "
            "value_source) VALUES (:tenant, :workspace, :id, 'dataset', 'x', 'planned')",
            planned_set,
        )
        exists = text("SELECT typed_ref_exists(:tenant, :workspace, 'paper', :paper)")
        named = {
            "tenant": alpha_world.tenant_id,
            "workspace": alpha["workspace"],
            "paper": alpha["paper"],
        }
        assert connection.execute(exists, named).scalar() is False
        own = {**scope, "paper": beta["paper"]}
        assert connection.execute(exists, own).scalar() is True


def test_functions_across_tenants_return_no_more_than_their_purpose(
    alpha_world: World, app_engine: Engine
) -> None:
    subject = f"{alpha_world.person(Role.VIEWER).subject}"
    with app_engine.connect() as connection:
        resolved = connection.execute(
            text("SELECT * FROM resolve_principal('dev', :subject)"), {"subject": subject}
        )
        assert set(resolved.keys()) == {
            "user_id",
            "tenant_id",
            "user_status",
            "tenant_status",
            "sessions_valid_from",
        }
        assert len(resolved.all()) == 1
        # An identity is found by its exact name, never by a pattern.
        for guess in ("%", "", subject[:-1], subject.upper()):
            assert (
                connection.execute(
                    text("SELECT * FROM resolve_principal('dev', :subject)"), {"subject": guess}
                ).all()
                == []
            )
        job = connection.execute(text("SELECT * FROM claim_ingestion_job('probe', 1)"))
        assert set(job.keys()) == {"job_id", "job_tenant_id", "job_workspace_id"}
        connection.rollback()


def test_an_api_token_is_found_by_its_exact_lookup_id_only(
    alpha_world: World, app_engine: Engine, owner_engine: Engine
) -> None:
    """The function hands out hashes across tenants, so it must not be a way to list tokens."""
    with owner_engine.connect() as connection:
        lookup_id = connection.execute(
            text("SELECT lookup_id FROM api_tokens WHERE id = :id"),
            {"id": alpha_world.ids["api_token"]},
        ).scalar_one()
    find = text("SELECT * FROM resolve_api_token(:lookup_id)")
    with app_engine.connect() as connection:
        (found,) = connection.execute(find, {"lookup_id": lookup_id}).all()
        assert str(found.token_id) == alpha_world.ids["api_token"]
        for guess in ("%", "", "_" * 16, lookup_id[:-1], lookup_id.swapcase(), None):
            assert connection.execute(find, {"lookup_id": guess}).all() == []


def test_sessions_are_ended_for_people_of_the_own_tenant_only(
    alpha_world: World, beta_world: World, app_engine: Engine
) -> None:
    end = text("SELECT end_user_sessions(:person)")
    with working_for(app_engine, beta_world) as connection:
        for person in (alpha_world.ids["person"], str(uuid4())):
            assert connection.execute(end, {"person": person}).scalar_one() is None
        own = connection.execute(end, {"person": beta_world.ids["person"]}).scalar_one()
        assert own is not None


def test_an_event_can_be_completed_only_by_the_worker_that_leased_it(
    alpha_world: World, app_engine: Engine, owner_engine: Engine
) -> None:
    with owner_engine.connect() as connection:
        event = connection.execute(
            text("SELECT id FROM outbox_events WHERE tenant_id = :tenant LIMIT 1"),
            {"tenant": alpha_world.tenant_id},
        ).scalar_one()
        # Leased by another worker. Never committed.
        connection.execute(
            text(
                "UPDATE outbox_events SET processed_at = NULL, lease_owner = 'worker-1', "
                "lease_expires_at = now() + interval '1 hour' WHERE id = :id"
            ),
            {"id": event},
        )
        connection.execute(
            text("SELECT complete_outbox_event(:id, 'worker-2', NULL)"), {"id": event}
        )
        after = connection.execute(
            text("SELECT processed_at, lease_owner FROM outbox_events WHERE id = :id"),
            {"id": event},
        ).one()
        connection.rollback()
    assert tuple(after) == (None, "worker-1")


# ------------------------------------------------------------------------------- the session
def test_the_tenant_of_a_session_ends_with_its_transaction(
    alpha_world: World, test_database: TestDatabaseSettings
) -> None:
    """Connections are pooled: the next request may get this one, and must not inherit it."""
    assert test_database.app_database_url is not None
    engine = create_engine(test_database.app_database_url, pool_size=1, max_overflow=0)
    count = text("SELECT count(*) FROM papers")
    try:
        for finish in ("commit", "rollback"):
            with engine.connect() as connection:
                as_tenant(connection, alpha_world.tenant_id)
                assert connection.execute(count).scalar_one() > 0
                getattr(connection, finish)()
            with engine.connect() as connection:
                assert connection.execute(count).scalar_one() == 0
    finally:
        engine.dispose()


def test_a_session_without_a_valid_tenant_sees_nothing(
    alpha_world: World, app_engine: Engine
) -> None:
    with app_engine.connect() as connection:
        for value in ("", str(uuid4())):
            connection.execute(
                text("SELECT set_config('app.tenant_id', :value, true)"), {"value": value}
            )
            assert connection.execute(text("SELECT count(*) FROM papers")).scalar() == 0
        connection.execute(text("SELECT set_config('app.tenant_id', '*', true)"))
        assert "invalid input syntax" in refused(connection, "SELECT count(*) FROM papers")


def test_a_service_running_as_the_schema_owner_does_not_become_ready(
    test_database: TestDatabaseSettings, app_engine: Engine, owner_engine: Engine
) -> None:
    """The owner is exempt from the policies, so the last line of defence would be gone."""
    assert test_database.database_url is not None
    assert test_database.app_database_url is not None
    assert bypasses_row_security(owner_engine) is True
    assert bypasses_row_security(app_engine) is False
    for url, ready in ((test_database.app_database_url, True), (test_database.database_url, False)):
        database = Database(url, pool_size=1)
        try:
            assert PostgresProbe(database).check() is ready
        finally:
            database.dispose()


def test_a_worker_does_not_start_as_the_schema_owner(
    test_database: TestDatabaseSettings, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The worker has no readiness check that anybody asks, so it stops at once instead."""
    assert test_database.database_url is not None
    assert test_database.app_database_url is not None

    def nothing(*_: object, **__: object) -> None:
        pytest.fail("the worker took work with a role that is exempt from the policies")

    monkeypatch.setattr(worker, "configure_logging", lambda _: None)
    monkeypatch.setattr(worker, "build_worker", nothing)
    owner = Settings(_env_file=None, environment="test", database_url=test_database.database_url)
    monkeypatch.setattr(worker, "get_settings", lambda: owner)
    assert worker.main(["--once"]) == 1

    runtime = owner.model_copy(update={"database_url": test_database.app_database_url})
    monkeypatch.setattr(worker, "get_settings", lambda: runtime)
    with pytest.raises(pytest.fail.Exception, match="took work"):
        worker.main(["--once"])


def test_an_error_never_carries_a_value_of_another_tenants_row(
    alpha_world: World, beta_world: World, app_engine: Engine
) -> None:
    """A cast that fails names the value it failed on, so it must run on visible rows only."""
    cast = "SELECT CAST(title AS integer) FROM papers WHERE title LIKE :marker"
    marker = f"%{alpha_world.marker}%"
    with working_for(app_engine, alpha_world) as connection:
        assert alpha_world.marker in refused(connection, cast, marker=marker)
    with working_for(app_engine, beta_world) as connection:
        assert connection.execute(text(cast), {"marker": marker}).all() == []


def test_another_role_of_the_database_cannot_take_work(owner_engine: Engine) -> None:
    """A role made later, for reports for example, must not be able to lease every tenant's
    events. The role is created in a transaction that is never committed."""
    name = f"reporting_{uuid4().hex[:8]}"
    with owner_engine.connect() as connection:
        connection.execute(text(f"CREATE ROLE {name} NOLOGIN"))
        connection.execute(text(f"GRANT USAGE ON SCHEMA public TO {name}"))
        connection.execute(text(f"SET LOCAL ROLE {name}"))
        for call in (
            "claim_outbox_events('x', 1, 1)",
            "claim_ingestion_job('x', 1)",
            "complete_outbox_event(uuidv7(), 'x', NULL)",
            "resolve_principal('dev', 'x')",
            "resolve_api_token('x')",
            "end_user_sessions(uuidv7())",
            "claim_lifecycle_work('x', 1)",
            "purge_rows(uuidv7(), 1)",
            "suspend_deletion_target(uuidv7())",
            "deletion_preview('project', uuidv7(), uuidv7())",
            "purge_active(uuidv7())",
        ):
            message = refused(connection, f"SELECT * FROM {call}")
            assert "permission denied for function" in message
        connection.rollback()
