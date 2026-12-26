"""Operator commands for accounts and access, and the step of a recovery that uses them
(ADR-035)."""

import inspect
import json
import time
from datetime import UTC, datetime
from typing import Any
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from research_backup.restore import Report, Restore
from sqlalchemy import Engine, func, select, text

from app import cli
from app.core.config import Settings
from app.infrastructure.postgres.tables.access import api_tokens
from app.infrastructure.postgres.tables.identity import users
from tests.integration.access_lab import Program, events, make_token
from tests.integration.conftest import Lab, TestDatabaseSettings, _lab

Output = tuple[int, list[dict[str, Any]], str]


@pytest.fixture
def lab(client: TestClient, owner_engine: Engine) -> Lab:
    return _lab(client, owner_engine, "account")


@pytest.fixture(autouse=True)
def owner_settings(test_database: TestDatabaseSettings, monkeypatch: pytest.MonkeyPatch) -> None:
    settings = Settings(
        _env_file=None, environment="test", migration_database_url=test_database.database_url
    )
    monkeypatch.setattr(cli, "get_settings", lambda: settings)


def run(capsys: pytest.CaptureFixture[str], *arguments: str) -> Output:
    capsys.readouterr()
    status = cli.main(list(arguments))
    captured = capsys.readouterr()
    return status, [json.loads(line) for line in captured.out.splitlines()], captured.err


def sessions_valid_from(engine: Engine, subject: str) -> datetime | None:
    with engine.connect() as connection:
        found: datetime | None = connection.execute(
            select(users.c.sessions_valid_from).where(users.c.external_subject == subject)
        ).scalar_one()
        return found


def test_a_disabled_account_is_closed_and_its_tokens_do_not_come_back(
    client: TestClient, owner_engine: Engine, lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    subject = lab.researcher.subject
    token = make_token(lab.researcher, lab.organization_id)
    program = Program(client, token["secret"])
    assert program.status() == 200

    status, [closed], _ = run(capsys, "disable-user", "--subject", subject)

    assert (status, closed["status"], closed["revoked_api_tokens"]) == (0, "suspended", 1)
    assert lab.researcher.request("GET", "/me").status_code == 401
    assert program.refusal() == "this API token was revoked"
    ended = sessions_valid_from(owner_engine, subject)
    assert ended is not None
    # Nobody else is touched.
    assert lab.viewer.request("GET", "/me").status_code == 200
    assert sessions_valid_from(owner_engine, lab.viewer.subject) is None

    status, [opened], _ = run(capsys, "enable-user", "--subject", subject)

    assert (status, opened["status"]) == (0, "active")
    assert lab.researcher.request("GET", "/me").status_code == 200
    # Sessions from before, or from while it was closed, stay ended.
    again = sessions_valid_from(owner_engine, subject)
    assert again is not None
    assert again > ended
    assert program.refusal() == "this API token was revoked"
    for action, before in (("user.disabled", "active"), ("user.enabled", "suspended")):
        (event,) = events(owner_engine, lab, action, closed["user_id"])
        assert (event.actor_kind, event.before_summary) == ("system", {"status": before})


@pytest.mark.parametrize("with_tokens", [False, True])
def test_ending_sessions_leaves_the_account_open(
    client: TestClient,
    owner_engine: Engine,
    lab: Lab,
    capsys: pytest.CaptureFixture[str],
    with_tokens: bool,
) -> None:
    program = Program(client, make_token(lab.viewer, lab.organization_id)["secret"])
    options = ["--revoke-api-tokens"] if with_tokens else []

    status, [ended], _ = run(capsys, "end-sessions", "--subject", lab.viewer.subject, *options)

    assert (status, ended["status"]) == (0, "active")
    assert ended["revoked_api_tokens"] == int(with_tokens)
    assert program.status() == (401 if with_tokens else 200)
    stored = sessions_valid_from(owner_engine, lab.viewer.subject)
    assert stored == datetime.fromisoformat(ended["sessions_valid_from"])
    assert len(events(owner_engine, lab, "user.sessions_ended", ended["user_id"])) == 1


@pytest.mark.parametrize("command", ["disable-user", "enable-user", "end-sessions"])
def test_an_unknown_account_is_reported(
    command: str, lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    status, lines, error = run(capsys, command, "--subject", f"nobody-{uuid4()}")

    assert (status, lines) == (1, [])
    assert "was not found" in error
    # The right name of another provider is somebody else.
    status, _, _ = run(capsys, command, "--subject", lab.viewer.subject, "--issuer", "https://x")
    assert status == 1


def test_all_access_of_one_tenant_is_ended_after_a_look(
    client: TestClient, owner_engine: Engine, lab: Lab, capsys: pytest.CaptureFixture[str]
) -> None:
    other = _lab(client, owner_engine, "bystander")
    program = Program(client, make_token(lab.researcher, lab.organization_id)["secret"])
    outside = Program(client, make_token(other.researcher, other.organization_id)["secret"])
    tenant = ["--tenant-id", str(lab.tenant_id)]

    _, [_, counted], _ = run(capsys, "revoke-all-access", *tenant, "--dry-run")
    assert counted == {"dry_run": True, "tenants": 1, "people": 4, "api_tokens": 1}
    assert program.status() == 200

    status, [_, done], _ = run(capsys, "revoke-all-access", *tenant)
    assert (status, done) == (0, {**counted, "dry_run": False})
    assert program.refusal() == "this API token was revoked"
    assert outside.status() == 200
    with owner_engine.connect() as connection:
        left = connection.execute(
            select(func.count())
            .select_from(users)
            .where(users.c.tenant_id == lab.tenant_id, users.c.sessions_valid_from.is_(None))
        ).scalar_one()
    assert left == 0
    assert len(events(owner_engine, lab, "tenant.access_revoked")) == 1
    assert run(capsys, "revoke-all-access", "--tenant-id", str(uuid4()))[0] == 1


# --------------------------------------------------------------------------- after a restore
def _rows(engine: Engine, table: str, row_id: str) -> str:
    with engine.connect() as connection:
        return str(
            connection.execute(
                text(f"SELECT to_jsonb(t)::text FROM {table} t WHERE id = :id"),  # noqa: S608
                {"id": row_id},
            ).scalar_one()
        )


def test_what_was_ended_after_the_backup_stays_ended_after_the_restore(
    client: TestClient,
    owner_engine: Engine,
    test_database: TestDatabaseSettings,
    lab: Lab,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The row of a token comes back as the backup has it: not revoked. The recovery must not
    leave it like that, so it runs the real command, as a process of its own."""
    made = make_token(lab.researcher, lab.organization_id)
    program, token_id = Program(client, made["secret"]), made["token"]["id"]
    backup = _rows(owner_engine, "api_tokens", token_id)
    lab.researcher.request("DELETE", f"/api-tokens/{token_id}")
    assert program.refusal() == "this API token was revoked"

    with owner_engine.begin() as connection:
        connection.execute(api_tokens.delete().where(api_tokens.c.id == UUID(token_id)))
        connection.execute(
            text(
                "INSERT INTO api_tokens "
                "SELECT * FROM jsonb_populate_record(NULL::api_tokens, CAST(:row AS jsonb))"
            ),
            {"row": backup},
        )
    # This is what the step is for.
    assert program.status() == 200

    monkeypatch.setenv("RESEARCH_MIGRATION_DATABASE_URL", str(test_database.database_url))
    restore = Restore.__new__(Restore)
    restore.report = _report()
    before = time.time()
    restore._revoke_access()

    assert restore.report.problems == []
    assert restore.report.details["revoked_access"]["api_tokens"] >= 1
    assert program.refusal() == "this API token was revoked"
    ended = sessions_valid_from(owner_engine, lab.researcher.subject)
    assert ended is not None
    assert ended.timestamp() >= before - 1


def test_a_recovery_that_could_not_end_access_says_so(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv(
        "RESEARCH_MIGRATION_DATABASE_URL",
        "postgresql+psycopg://nobody:nothing@127.0.0.1:9/none?connect_timeout=1",
    )
    restore = Restore.__new__(Restore)
    restore.report = _report()
    restore._revoke_access()

    [problem] = restore.report.problems
    assert "run revoke-all-access by hand before anybody uses the system" in problem


def _report() -> Report:
    return Report("set", "0" * 64, "2026-12-24T00:00:00Z", datetime.now(UTC))


def test_the_recovery_ends_access_before_it_proves_the_result() -> None:
    """The step is part of every restore, after the migrations that make its columns."""
    steps = inspect.getsource(Restore.run)
    order = [
        steps.index(step)
        for step in ("self._migrate(", "self._revoke_access()", "installation.verify(")
    ]
    assert order == sorted(order)
