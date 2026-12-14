"""Checks shared by the analysis services."""

from uuid import UUID

from app.domain.common.errors import ConflictError, InvalidInputError

STALE = "the record changed since it was read; reload it and try again"
MAX_TEXT = 4_000
MAX_SHORT_TEXT = 500


def check_version(current: int, expected: int | None) -> None:
    """Refuse a change made from an outdated copy of the record."""
    if expected is not None and expected != current:
        raise ConflictError(STALE)


def required_text(value: str | None, name: str, *, limit: int = MAX_TEXT) -> str:
    text = optional_text(value, name, limit=limit)
    if text is None:
        raise InvalidInputError(f"{name} must not be empty")
    return text


def optional_text(value: str | None, name: str, *, limit: int = MAX_TEXT) -> str | None:
    if value is None:
        return None
    text = value.strip()
    if "\x00" in text:
        raise InvalidInputError(f"{name} must not contain NUL characters")
    if len(text) > limit:
        raise InvalidInputError(f"{name} is longer than {limit} characters")
    return text or None


def text_list(values: list[str] | tuple[str, ...], name: str, *, limit: int = 20) -> list[str]:
    if len(values) > limit:
        raise InvalidInputError(f"{name} holds more than {limit} items")
    items = [optional_text(v, name, limit=MAX_TEXT) for v in values]
    return [item for item in items if item]


def distinct(ids: list[UUID], name: str) -> list[UUID]:
    if len(set(ids)) != len(ids):
        raise InvalidInputError(f"{name} lists an item twice")
    return ids
