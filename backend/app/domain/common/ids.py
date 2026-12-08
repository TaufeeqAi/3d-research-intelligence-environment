"""Identifiers. UUIDv7 keeps new rows close together in indexes and sorts by creation time."""

from uuid import UUID, uuid7


def new_id() -> UUID:
    return uuid7()
