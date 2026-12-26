"""Counts kept inside this process: for local work and tests, for what one process can carry,
and for the time during which Redis cannot be reached."""

import threading
import time
from collections import Counter
from collections.abc import Callable, Sequence

from app.application.limits import (
    MICROSECONDS,
    Bucket,
    Level,
    NoPlaceError,
    Place,
    Release,
    Taken,
)


def _now() -> int:
    return int(time.monotonic() * MICROSECONDS)


class MemoryLimitStore:
    # Somebody who sends requests from ever new addresses must not fill the memory.
    MAX_BUCKETS = 50_000

    def __init__(self, clock: Callable[[], int] = _now) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        # When each bucket will be full again. A full bucket needs no entry.
        self._full_at: dict[str, int] = {}
        self._places: Counter[str] = Counter()

    def take(self, buckets: Sequence[Bucket]) -> Taken:
        with self._lock:
            now = self._clock()
            full_at = [max(self._full_at.get(bucket.key, 0), now) for bucket in buckets]
            levels = [
                Level.of(at, now, bucket.quota) for at, bucket in zip(full_at, buckets, strict=True)
            ]
            allowed = all(level.wait == 0 for level in levels)
            if not allowed:
                return Taken(False, tuple(levels))
            for index, bucket in enumerate(buckets):
                at = full_at[index] + bucket.quota.step
                self._full_at[bucket.key] = at
                levels[index] = Level.of(at, now, bucket.quota)
            if len(self._full_at) > self.MAX_BUCKETS:
                self._forget(now)
            return Taken(True, tuple(levels))

    def _forget(self, now: int) -> None:
        """Drop the buckets that are full. When that is not enough, also those that are nearest
        to it: they are the ones that say least."""
        kept = sorted(((at, key) for key, at in self._full_at.items() if at > now), reverse=True)
        self._full_at = {key: at for at, key in kept[: self.MAX_BUCKETS // 2]}

    def hold(self, places: Sequence[Place]) -> Release:
        with self._lock:
            for index, place in enumerate(places):
                if self._places[place.key] >= place.limit:
                    raise NoPlaceError(index)
            for place in places:
                self._places[place.key] += 1
        released = False

        def release() -> None:
            nonlocal released
            with self._lock:
                if released:
                    return
                released = True
                for place in places:
                    self._places[place.key] -= 1
                    if self._places[place.key] <= 0:
                        del self._places[place.key]

        return release

    def close(self) -> None:
        """Nothing to close: the counts end with the process."""
