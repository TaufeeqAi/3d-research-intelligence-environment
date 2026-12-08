"""Object storage adapters behind the ``BlobStore`` port.

Every key starts with ``tenants/<tenant id>/``. :class:`TenantScopedStore` refuses any other key
for the tenant it was opened for, so a bug that builds a key for the wrong tenant fails instead
of reading or overwriting another tenant's bytes (SEC-TI-2).
"""

import re
from pathlib import Path
from typing import Protocol
from uuid import UUID

from app.domain.common.errors import NotFoundError, PermissionDeniedError

_KEY = re.compile(r"^tenants/[0-9a-f-]{36}/[A-Za-z0-9._/\-]+$")


class _Store(Protocol):
    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def exists(self, key: str) -> bool: ...


def check_key(key: str) -> str:
    if not _KEY.fullmatch(key) or ".." in key or "//" in key:
        raise PermissionDeniedError("object keys are derived by the backend and tenant-scoped")
    return key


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
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.with_name(path.name + ".partial")
        temporary.write_bytes(data)
        temporary.replace(path)

    def get(self, key: str) -> bytes:
        path = self._path(key)
        if not path.is_file():
            raise NotFoundError("stored object", key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        return self._path(key).is_file()


class TenantScopedStore:
    """A view of a store that can only touch one tenant's keys."""

    def __init__(self, store: _Store, tenant_id: UUID) -> None:
        self._store = store
        self._prefix = f"tenants/{tenant_id}/"

    def _check(self, key: str) -> str:
        if not check_key(key).startswith(self._prefix):
            raise PermissionDeniedError("this object belongs to another tenant")
        return key

    def put(self, key: str, data: bytes, media_type: str) -> None:
        self._store.put(self._check(key), data, media_type)

    def get(self, key: str) -> bytes:
        return self._store.get(self._check(key))

    def exists(self, key: str) -> bool:
        return self._store.exists(self._check(key))
