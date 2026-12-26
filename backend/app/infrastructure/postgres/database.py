"""Database engine and session factory.

Access is synchronous (SQLAlchemy 2 + psycopg 3). FastAPI runs synchronous dependencies and
handlers in its thread pool. This keeps behaviour identical on Linux and Windows development
machines; revisit only if profiling shows the thread pool is a bottleneck.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Engine, create_engine, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session, sessionmaker

from app.core.logging import get_logger

logger = get_logger(__name__)


class Database:
    def __init__(self, url: str, *, pool_size: int = 5) -> None:
        self.engine: Engine = create_engine(
            url,
            pool_size=pool_size,
            # A connection the server dropped is replaced before it is used, so the pool heals
            # itself after a restart of the database.
            pool_pre_ping=True,
            connect_args={
                "connect_timeout": 5,
                # Notice a database host that vanished without closing its connections (power,
                # network) in about a minute instead of after the system default of two hours.
                "keepalives_idle": 30,
                "keepalives_interval": 10,
                "keepalives_count": 3,
                # Linux only; ignored elsewhere.
                "tcp_user_timeout": 60_000,
            },
        )
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A unit of work: commits on success, rolls back on error."""
        with self._sessions() as session, session.begin():
            yield session

    def dispose(self) -> None:
        self.engine.dispose()


# Row-level security does not apply to a superuser, a role with BYPASSRLS, or the owner of the
# tables and the roles that are members of it.
_BYPASSES_ROW_SECURITY = text(
    """
    SELECT r.rolsuper OR r.rolbypassrls OR EXISTS (
      SELECT 1 FROM pg_class c
      WHERE c.relnamespace = 'public'::regnamespace AND c.relkind = 'r' AND c.relrowsecurity
        AND pg_has_role(r.oid, c.relowner, 'USAGE'))
    FROM pg_roles r WHERE r.rolname = current_user
    """
)


def bypasses_row_security(engine: Engine) -> bool:
    """Whether the role of this connection is exempt from the tenant policies (SEC-TI-3).

    The policies are the layer that holds when the application has a bug. A deployment that
    runs the API as the schema owner would lose them without any other sign.
    """
    with engine.connect() as connection:
        return bool(connection.execute(_BYPASSES_ROW_SECURITY).scalar_one())


class PostgresProbe:
    """Readiness probe for the canonical database: it answers, and it isolates tenants."""

    name = "database"

    def __init__(self, database: Database) -> None:
        self._database = database

    def check(self) -> bool:
        try:
            exempt = bypasses_row_security(self._database.engine)
        except SQLAlchemyError as error:
            logger.warning("readiness.database_unavailable", error_type=type(error).__name__)
            return False
        if exempt:
            logger.error("readiness.database_role_bypasses_row_level_security")
        return not exempt
