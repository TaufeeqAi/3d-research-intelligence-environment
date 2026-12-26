"""Settings and clocks for the request limits in tests."""

from typing import Any

from app.application.limits import MICROSECONDS

_MANY = 1_000_000

# A test run asks more in a minute than any person. Tests of the limits themselves set their own.
OUT_OF_THE_WAY: dict[str, Any] = {
    "limit_reads": (_MANY, _MANY),
    "limit_writes": (_MANY, _MANY),
    "limit_searches": (_MANY, _MANY),
    "limit_uploads": (_MANY, _MANY),
    "limit_model_work": (_MANY, _MANY),
    "limit_exports": (_MANY, _MANY),
    "limit_public": _MANY,
    "limit_failed_sign_ins": _MANY,
}


class Clock:
    """Time that passes when a test says so."""

    def __init__(self) -> None:
        self.microseconds = 1_800_000_000 * MICROSECONDS

    def __call__(self) -> int:
        return self.microseconds

    def seconds(self) -> float:
        return self.microseconds / MICROSECONDS

    def forward(self, seconds: float) -> None:
        self.microseconds += round(seconds * MICROSECONDS)
