"""Object storage adapters behind the ``BlobStore`` port.

Every key starts with ``tenants/<tenant id>/``. :class:`TenantScopedStore` refuses any other key
for the tenant it was opened for, so a bug that builds a key for the wrong tenant fails instead
of reading or overwriting another tenant's bytes (SEC-TI-2).

The one exception is the deletion ledger (ADR-031), which has to outlive the tenants it names.
No tenant's store can reach it.

Deleting by prefix is offered for exactly three shapes of prefix: a tenant's, a workspace's and
a project's. Anything shorter or different is refused, so no mistake in a caller can empty more
than one of those.
"""

import contextlib
import os
import re
import shutil
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import BinaryIO, Protocol
from uuid import UUID

from app.core.logging import get_logger
from app.core.metrics import count_boundary_violation
from app.domain.common.errors import NotFoundError, PermissionDeniedError, UnavailableError

logger = get_logger(__name__)

LEDGER_PREFIX = "deletion-ledger/"

_BLOCK = 1024 * 1024
_ID = "[0-9a-f-]{36}"
_KEY = re.compile(rf"^(tenants/{_ID}/[A-Za-z0-9._/\-]+|{LEDGER_PREFIX}{_ID}\.json)$")
_DELETABLE = re.compile(rf"^tenants/{_ID}/(workspaces/{_ID}/(projects/{_ID}/)?)?$")


class _Store(Protocol):
    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...
    def delete(self, key: str) -> None: ...


def log_outage(operation: str, error: Exception) -> None:
    logger.warning(
        "storage.unavailable",
        operation=operation,
        error_type=type(error).__name__,
        errno=getattr(error, "errno", None),
    )


def storage_outage(operation: str, error: Exception) -> UnavailableError:
    """The error callers see when the store fails. The cause goes to the log only: it can name
    hosts, paths and buckets."""
    log_outage(operation, error)
    if operation == "put":
        return UnavailableError("the file store could not save the file; try again shortly")
    return UnavailableError("the file store cannot be reached right now; try again shortly")


def check_key(key: str) -> str:
    if not _KEY.fullmatch(key) or ".." in key or "//" in key:
        raise PermissionDeniedError("object keys are derived by the backend and tenant-scoped")
    return key


def check_deletable(prefix: str) -> str:
    if not _DELETABLE.fullmatch(prefix):
        raise PermissionDeniedError(
            "only the objects of a tenant, a workspace or a project can be deleted together"
        )
    return prefix


class FilesystemBlobStore:
    """Stores objects as files under a root directory. For local development and tests."""

    def __init__(self, root: Path) -> None:
        self._root = root.resolve()
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        path = (self._root / check_key(key)).resolve()
        if not path.is_relative_to(self._root):  # pragma: no cover - check_key forbids it
            raise PermissionDeniedError("object key escapes the storage root")
        return path

    def put(self, key: str, data: bytes, media_type: str) -> None:
        path = self._path(key)
        temporary = path.with_name(path.name + ".partial")
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary.write_bytes(data)
            temporary.replace(path)
        except OSError as error:  # the disk is full, read-only or failing
            raise storage_outage("put", error) from error
        finally:
            with contextlib.suppress(OSError):
                temporary.unlink(missing_ok=True)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        try:
            return path.read_bytes()
        except (FileNotFoundError, IsADirectoryError) as error:
            raise NotFoundError("stored object", key) from error
        except OSError as error:
            if not path.is_file():  # Windows reports a directory as a permission error
                raise NotFoundError("stored object", key) from error
            raise storage_outage("get", error) from error

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()

    def put_file(self, key: str, path: Path, media_type: str, progress: Callable[[], None]) -> None:
        target = self._path(key)
        target.parent.mkdir(parents=True, exist_ok=True)
        temporary = target.with_name(target.name + ".partial")
        try:
            with path.open("rb") as source, temporary.open("wb") as copy:
                while block := source.read(_BLOCK):
                    copy.write(block)
                    progress()
            temporary.replace(target)
        finally:
            temporary.unlink(missing_ok=True)

    def open(self, key: str) -> BinaryIO:
        path = self._path(key)
        if not path.is_file():
            raise NotFoundError("stored object", key)
        return path.open("rb")

    def delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    def _files_under(self, prefix: str) -> Iterator[Path]:
        folder = self._root / check_deletable(prefix)
        # Unfinished ".partial" files are found too: they hold the same content.
        return (path for path in folder.rglob("*") if not path.is_dir())

    def delete_prefix(self, prefix: str, limit: int) -> int:
        removed = 0
        for path in self._files_under(prefix):
            if removed == limit:
                return removed
            path.unlink(missing_ok=True)
            removed += 1
        # Only empty folders are left. One that cannot be removed now holds nothing.
        shutil.rmtree(self._root / prefix, ignore_errors=True)
        return removed

    def has_prefix(self, prefix: str) -> bool:
        return next(self._files_under(prefix), None) is not None

    def ledger_keys(self) -> Iterator[str]:
        folder = self._root / LEDGER_PREFIX
        for path in sorted(folder.glob("*.json")):
            yield f"{LEDGER_PREFIX}{path.name}"

    def reachable(self) -> bool:
        """Whether files can be read and written there."""
        return os.access(self._root, os.R_OK | os.W_OK)


class TenantScopedStore:
    """A view of a store that can only touch one tenant's keys."""

    def __init__(self, store: _Store, tenant_id: UUID) -> None:
        self._store = store
        self._prefix = f"tenants/{tenant_id}/"

    def _check(self, key: str) -> str:
        if not check_key(key).startswith(self._prefix):
            count_boundary_violation("object_storage")
            raise PermissionDeniedError("this object belongs to another tenant")
        return key

    def put(self, key: str, data: bytes, media_type: str) -> None:
        self._store.put(self._check(key), data, media_type)

    def get(self, key: str) -> bytes:
        return self._store.get(self._check(key))

    def exists(self, key: str) -> bool:
        return self._store.exists(self._check(key))

    def delete(self, key: str) -> None:
        self._store.delete(self._check(key))
