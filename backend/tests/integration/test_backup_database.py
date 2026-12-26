"""The backup tool reads the schema the migrations make (ADR-032).

It empties the application's schemas before it restores over an old installation, and compares
their rules with those at the backup. One it does not know would stop the first and hide from the
second.
"""

from collections.abc import Iterator
from typing import Any

import psycopg
import pytest
from research_backup.database import SCHEMAS, Server, catalog, row_counts, tables

from tests.integration.conftest import TestDatabaseSettings


@pytest.fixture
def connection(
    test_database: TestDatabaseSettings, owner_engine: object
) -> Iterator[psycopg.Connection[tuple[Any, ...]]]:
    with Server.from_url(str(test_database.database_url)).connect() as opened:
        yield opened


def test_every_schema_of_the_application_is_known(
    connection: psycopg.Connection[tuple[Any, ...]],
) -> None:
    found = connection.execute(
        "SELECT nspname FROM pg_namespace "
        "WHERE nspname !~ '^pg_' AND nspname <> 'information_schema'"
    )
    assert {row[0] for row in found} == set(SCHEMAS)


def test_the_guard_of_deletions_is_counted_and_compared(
    connection: psycopg.Connection[tuple[Any, ...]],
) -> None:
    assert "purge_guard.extra_rules" in tables(connection)
    assert row_counts(connection)["purge_guard.extra_rules"] > 0
    rules = catalog(connection)
    [guard] = [rule for rule in rules["privileges"] if rule.startswith("schema purge_guard ")]
    # Whoever could write there could delete what is meant to stay.
    assert "research_app" not in guard
    assert any(rule.startswith("purge_guard.sessions ") for rule in rules["tables"])


def test_privileges_that_say_no_more_than_the_default_are_no_difference(
    connection: psycopg.Connection[tuple[Any, ...]],
) -> None:
    """A dump leaves such a list out, so the restored table has none."""
    connection.execute("CREATE TABLE purge_guard.written_out (id int)")
    before = catalog(connection)
    connection.execute("REVOKE ALL ON purge_guard.written_out FROM PUBLIC")
    assert catalog(connection) == before
    connection.execute("GRANT SELECT ON purge_guard.written_out TO research_app")
    assert catalog(connection) != before
    connection.rollback()
