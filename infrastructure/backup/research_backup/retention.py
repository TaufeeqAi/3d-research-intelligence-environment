"""Which sets are kept and which are removed. No input or output here, only the rule."""

from collections.abc import Hashable, Iterable
from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True, slots=True)
class Retention:
    """The newest set of each of the last N days, ISO weeks and months that have one."""

    daily: int
    weekly: int
    monthly: int


@dataclass(frozen=True, slots=True)
class SetFacts:
    set_id: str
    created_at: datetime
    # Nothing the database refers to was missing when it was made.
    complete: bool
    # It was decrypted and checked, or restored in a drill.
    verified: bool


def sets_to_remove(sets: Iterable[SetFacts], keep: Retention) -> list[SetFacts]:
    """The sets no rule keeps, oldest first.

    Whatever the numbers say, three sets always stay: the newest, the newest complete one and the
    newest verified one. The last matters most: when backups have been broken for weeks and
    nobody noticed, that set is the only one known to work, and it is the oldest of all.
    """
    newest_first = sorted(sets, key=lambda item: (item.created_at, item.set_id), reverse=True)
    kept: set[str] = set()
    for always in (
        newest_first,
        [item for item in newest_first if item.complete],
        [item for item in newest_first if item.verified],
    ):
        kept.update(item.set_id for item in always[:1])

    for period, count in (
        (_day, keep.daily),
        (_week, keep.weekly),
        (_month, keep.monthly),
    ):
        chosen: dict[Hashable, SetFacts] = {}
        for item in newest_first:
            key = period(item.created_at)
            current = chosen.get(key)
            if current is None:
                if len(chosen) == count:
                    break
                chosen[key] = item
            elif item.complete and not current.complete:
                # A complete set stands for its day before a newer one with something missing.
                chosen[key] = item
        kept.update(item.set_id for item in chosen.values())
    return [item for item in reversed(newest_first) if item.set_id not in kept]


def _day(moment: datetime) -> Hashable:
    return moment.date()


def _week(moment: datetime) -> Hashable:
    return moment.isocalendar()[:2]


def _month(moment: datetime) -> Hashable:
    return (moment.year, moment.month)
