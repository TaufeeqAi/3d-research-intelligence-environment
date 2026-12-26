"""The commands of the runbooks work: SQL against the current schema, and commands of the CLI.

Nobody notices that a runbook is out of date until it is needed, at the worst time.
"""

import re
import shlex
from pathlib import Path
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, text

from app.cli import _parser
from tests.integration.conftest import _lab

OPERATIONS = Path(__file__).resolve().parents[3] / "docs" / "operations"
PAGES = {
    path.relative_to(OPERATIONS).as_posix(): path.read_text(encoding="utf-8")
    for path in sorted(OPERATIONS.rglob("*.md"))
}
_BLOCK = re.compile(r"^ *```(\w+)\n(.*?)^ *```$", re.MULTILINE | re.DOTALL)


def _blocks(language: str) -> list[tuple[str, str]]:
    return [
        (page, block)
        for page, content in PAGES.items()
        for found, block in _BLOCK.findall(content)
        if found == language
    ]


def _filled(sql: str) -> str:
    """The statement with a value in each place that says what to put there."""
    for placeholder, value in (
        ("<pid>", "0"),
        ("<start>", "2026-01-01T00:00Z"),
        ("<end>", "2026-01-02T00:00Z"),
        ("<issuer>", "https://issuer.example"),
        ("<subject>", "somebody"),
        ("<sha256>", "0" * 64),
        ("<user id>", str(uuid4())),
        ("<token id>", str(uuid4())),
        ("<lookup id>", "0" * 16),
        ("<job id>", str(uuid4())),
    ):
        sql = sql.replace(placeholder, value)
    assert "<" not in re.sub(r"<[=>]?\s", "", sql), f"no value for a placeholder in: {sql}"
    return sql


STATEMENTS = [
    pytest.param(statement, id=f"{page}-{number}")
    for number, (page, block) in enumerate(_blocks("sql"))
    for statement in block.split(";")
    if statement.strip()
]


@pytest.mark.parametrize("statement", STATEMENTS)
def test_the_sql_of_a_runbook_runs(owner_engine: Engine, statement: str) -> None:
    with owner_engine.connect() as connection:
        connection.execute(text(_filled(statement)))
        connection.rollback()


def test_the_cli_commands_of_the_runbooks_exist() -> None:
    commands = [
        line.split("api:cli", 1)[1]
        for _, block in _blocks("sh")
        for line in block.splitlines()
        if "pnpm api:cli" in line
    ]
    assert len(commands) >= 6
    for command in commands:
        filled = re.sub(r"<registered user>", "somebody", command)
        filled = re.sub(r"<[^>]+>", str(uuid4()), filled)
        _parser().parse_args(shlex.split(filled))


def test_tables_a_runbook_calls_unprotected_are_the_only_ones(owner_engine: Engine) -> None:
    """The page about a suspected leak lists the tables without row-level security."""
    page = PAGES["runbooks/suspected-cross-tenant-leak.md"]
    [query] = [block for _, block in _blocks("sql") if "relrowsecurity" in block]
    with owner_engine.connect() as connection:
        tables = set(connection.execute(text(query)).scalars())

    listed = page.split("must return only", 1)[1].split("which hold", 1)[0]
    assert tables == set(re.findall(r"`(\w+)`", listed))


def test_a_locked_account_is_refused_from_the_next_request_on(
    client: TestClient, owner_engine: Engine
) -> None:
    """What the page about a compromised account rests on."""
    lab = _lab(client, owner_engine, "locked")
    subject = {"X-Dev-Subject": f"{lab.slug}-researcher"}
    [lock] = [block for _, block in _blocks("sql") if "UPDATE users" in block]
    assert client.get("/api/v1/me", headers=subject).status_code == 200

    with owner_engine.begin() as connection:
        issuer = connection.execute(
            text("SELECT issuer FROM users WHERE external_subject = :subject"),
            {"subject": subject["X-Dev-Subject"]},
        ).scalar_one()
        statement = lock.replace("<issuer>", issuer).replace("<subject>", subject["X-Dev-Subject"])
        connection.execute(text(statement))

    assert client.get("/api/v1/me", headers=subject).status_code == 401
