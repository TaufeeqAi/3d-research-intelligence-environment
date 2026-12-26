"""Telling an unusable database apart from a wrong statement.

When PostgreSQL is stopped, restarting, out of connections or out of disk, the caller did nothing
wrong and can simply try again later. Those errors become :class:`UnavailableError`, which the
API answers with a 503 problem document and the worker treats as a reason to wait. Everything
else keeps its own meaning.

The driver's message names hosts, ports and roles, so it goes to the log and never into the error.
"""

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy.exc import DBAPIError, InterfaceError, OperationalError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from app.core.logging import get_logger
from app.domain.common.errors import UnavailableError

logger = get_logger(__name__)

_UNREACHABLE = "the database cannot be reached right now; try again shortly"
_BUSY = "the database is busy; try again shortly"

# Classes of SQLSTATE that describe the server, not the statement: connection exception, invalid
# authorization, insufficient resources (disk full, too many connections), system error.
_OUTAGE_CLASSES = frozenset({"08", "28", "53", "58"})
_OUTAGE_STATES = frozenset(
    {
        "25006",  # read-only: a standby that has not been promoted yet
        "57P01",  # admin shutdown
        "57P02",  # crash shutdown
        "57P03",  # cannot connect now (starting up, in recovery)
    }
)
# The statement lost to another one and can be repeated as it is.
_BUSY_STATES = frozenset({"40001", "40P01", "55P03"})


def outage_of(error: Exception) -> UnavailableError | None:
    """The outage behind a database error, or None when the database itself is fine."""
    if isinstance(error, PoolTimeoutError):
        return UnavailableError(_BUSY)
    if not isinstance(error, DBAPIError):
        return None
    sqlstate = getattr(error.orig, "sqlstate", None)
    if sqlstate in _BUSY_STATES:
        return UnavailableError(_BUSY)
    if sqlstate in _OUTAGE_STATES or (sqlstate or "")[:2] in _OUTAGE_CLASSES:
        return UnavailableError(_UNREACHABLE)
    # Without a state the server never answered: refused, reset, or closed in the middle.
    lost = error.connection_invalidated or isinstance(error, (OperationalError, InterfaceError))
    return UnavailableError(_UNREACHABLE) if sqlstate is None and lost else None


@contextmanager
def outages_reported() -> Iterator[None]:
    """Raise UnavailableError for errors that mean the database cannot be used."""
    try:
        yield
    except (DBAPIError, PoolTimeoutError) as error:
        outage = outage_of(error)
        if outage is None:
            raise
        logger.warning(
            "database.unavailable",
            error_type=type(error).__name__,
            sqlstate=getattr(getattr(error, "orig", None), "sqlstate", None),
        )
        raise outage from error
