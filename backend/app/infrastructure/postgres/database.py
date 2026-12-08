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
            pool_pre_ping=True,
            connect_args={"connect_timeout": 5},
        )
        self._sessions = sessionmaker(bind=self.engine, expire_on_commit=False)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """A unit of work: commits on success, rolls back on error."""
        with self._sessions() as session, session.begin():
            yield session

    def dispose(self) -> None:
        self.engine.dispose()


class PostgresProbe:
    """Readiness probe for the canonical database."""

    name = "database"

    def __init__(self, database: Database) -> None:
        self._database = database

    def check(self) -> bool:
        try:
            with self._database.engine.connect() as connection:
                connection.execute(text("SELECT 1"))
        except SQLAlchemyError as error:
            logger.warning("readiness.database_unavailable", error_type=type(error).__name__)
            return False
        return True
