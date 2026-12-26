import pytest
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.exc import ProgrammingError

from app.core.config import Settings
from app.main import create_app
from tests.integration.conftest import TestDatabaseSettings


def _current_revision(url: str) -> str | None:
    engine = create_engine(url)
    try:
        with engine.connect() as connection:
            exists = connection.execute(text("SELECT to_regclass('public.alembic_version')"))
            if exists.scalar() is None:
                return None
            return connection.execute(text("SELECT version_num FROM alembic_version")).scalar()
    finally:
        engine.dispose()


def test_migrations_upgrade_downgrade_and_upgrade_again(
    alembic_config: Config, test_database: TestDatabaseSettings
) -> None:
    assert test_database.database_url is not None
    head = ScriptDirectory.from_config(alembic_config).get_current_head()

    command.upgrade(alembic_config, "head")
    assert _current_revision(test_database.database_url) == head

    command.downgrade(alembic_config, "base")
    assert _current_revision(test_database.database_url) is None

    command.upgrade(alembic_config, "head")
    assert _current_revision(test_database.database_url) == head


def test_application_role_is_least_privilege(test_database: TestDatabaseSettings) -> None:
    """SEC-TI-3: the runtime role cannot bypass row-level security or change the schema."""
    assert test_database.app_database_url is not None
    engine = create_engine(test_database.app_database_url)
    try:
        with engine.connect() as connection:
            role = connection.execute(
                text(
                    "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole "
                    "FROM pg_roles WHERE rolname = current_user"
                )
            ).one()
            assert tuple(role) == (False, False, False, False)

            with pytest.raises(ProgrammingError, match="permission denied"):
                connection.execute(text("CREATE TABLE should_not_exist (id integer)"))
    finally:
        engine.dispose()


def test_application_role_can_read_tables_created_by_migrations(
    alembic_config: Config, test_database: TestDatabaseSettings
) -> None:
    """Default privileges grant the runtime role DML on tables the schema owner creates."""
    assert test_database.app_database_url is not None
    command.upgrade(alembic_config, "head")
    engine = create_engine(test_database.app_database_url)
    try:
        with engine.connect() as connection:
            assert connection.execute(text("SELECT count(*) FROM alembic_version")).scalar() == 1
    finally:
        engine.dispose()


def test_readiness_reports_ready_against_a_real_database(
    test_database: TestDatabaseSettings,
) -> None:
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="WARNING",
        database_url=test_database.app_database_url,
        vector_backend="memory",
    )
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health/ready")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ready",
        "checks": {"database": "ok", "search_index": "ok", "object_storage": "ok"},
    }
