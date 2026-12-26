"""The deletion ledger as objects next to the stored files (ADR-031).

A database that is restored from a backup has forgotten every deletion made since. The files it
described are in another system, and so is this ledger: one small object per request, under a
prefix that belongs to no tenant, with identifiers and times only.
"""

import json
from collections.abc import Iterator
from typing import Protocol
from uuid import UUID

from app.domain.common.errors import InvalidInputError, NotFoundError
from app.domain.lifecycle.models import LedgerEntry
from app.infrastructure.storage import LEDGER_PREFIX


class _Store(Protocol):
    def put(self, key: str, data: bytes, media_type: str) -> None: ...
    def get(self, key: str) -> bytes: ...
    def ledger_keys(self) -> Iterator[str]: ...


def parse_entry(data: bytes | str) -> LedgerEntry:
    try:
        decoded = json.loads(data)
    except ValueError as error:
        raise InvalidInputError("this is not a deletion ledger entry: not JSON") from error
    if not isinstance(decoded, dict):
        raise InvalidInputError("this is not a deletion ledger entry: not an object")
    return LedgerEntry.from_json(decoded)


class StoredDeletionLedger:
    def __init__(self, store: _Store) -> None:
        self._store = store

    @staticmethod
    def _key(request_id: UUID) -> str:
        return f"{LEDGER_PREFIX}{request_id}.json"

    def write(self, entry: LedgerEntry) -> None:
        data = json.dumps(entry.as_json(), sort_keys=True).encode()
        self._store.put(self._key(entry.request_id), data, "application/json")

    def read(self, request_id: UUID) -> LedgerEntry | None:
        try:
            data = self._store.get(self._key(request_id))
        except NotFoundError:
            return None
        return parse_entry(data)

    def entries(self) -> Iterator[LedgerEntry]:
        for key in self._store.ledger_keys():
            yield parse_entry(self._store.get(key))
