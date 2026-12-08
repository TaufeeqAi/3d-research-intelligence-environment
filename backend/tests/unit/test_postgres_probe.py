from app.infrastructure.postgres.database import Database, PostgresProbe


def test_probe_reports_unavailable_instead_of_raising() -> None:
    # Port 1 on loopback refuses connections immediately; no database is needed.
    database = Database("postgresql+psycopg://nobody:nothing@127.0.0.1:1/none")
    try:
        assert PostgresProbe(database).check() is False
    finally:
        database.dispose()
