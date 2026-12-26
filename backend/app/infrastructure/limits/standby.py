"""What happens to the limits while Redis cannot be reached (ADR-034).

Refusing everything would turn the loss of a cache into an outage. Allowing everything would
take the limits away when they may be needed most, and somebody who can overload Redis could
switch them off. So each process counts for itself with a share of every limit: with a share of
one over the number of processes, all of them together allow what Redis did.
"""

import math
import threading
import time
from collections.abc import Callable, Sequence

from app.application.limits import (
    Bucket,
    LimitStore,
    Place,
    Release,
    StoreUnavailableError,
    Taken,
    scaled,
)
from app.core.logging import get_logger

logger = get_logger(__name__)


class StandbyLimitStore:
    def __init__(
        self,
        shared: LimitStore,
        local: LimitStore,
        *,
        share: float,
        retry_seconds: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._shared = shared
        self._local = local
        self._share = share
        self._retry_seconds = retry_seconds
        self._clock = clock
        self._lock = threading.Lock()
        # None while the shared store answers; otherwise when it is asked again.
        self._ask_again: float | None = None

    def _ask[T](self, shared: Callable[[], T], local: Callable[[], T]) -> T:
        with self._lock:
            now = self._clock()
            waiting = self._ask_again is not None and now < self._ask_again
            if self._ask_again is not None and not waiting:
                # This request finds out whether it is back. The others go on without it,
                # and do not wait for a server that hangs.
                self._ask_again = now + self._retry_seconds
        if waiting:
            return local()
        try:
            answer = shared()
        except StoreUnavailableError as error:
            self._lost(error)
            return local()
        except Exception:
            self._found()  # it answered, if only with a refusal
            raise
        self._found()
        return answer

    def _lost(self, error: StoreUnavailableError) -> None:
        with self._lock:
            first = self._ask_again is None
            self._ask_again = self._clock() + self._retry_seconds
        if first:  # once, not with every request
            cause = error.__cause__ or error
            logger.error("limits.shared_store_lost", error_type=type(cause).__name__)

    def _found(self) -> None:
        with self._lock:
            back = self._ask_again is not None
            self._ask_again = None
        if back:
            logger.warning("limits.shared_store_back")

    def take(self, buckets: Sequence[Bucket]) -> Taken:
        return self._ask(
            lambda: self._shared.take(buckets),
            lambda: self._local.take(
                [Bucket(bucket.key, scaled(bucket.quota, self._share)) for bucket in buckets]
            ),
        )

    def hold(self, places: Sequence[Place]) -> Release:
        # The release belongs to the store that gave the place, whatever happens in between.
        return self._ask(
            lambda: self._shared.hold(places),
            lambda: self._local.hold(
                [Place(place.key, math.ceil(place.limit * self._share)) for place in places]
            ),
        )

    def close(self) -> None:
        self._shared.close()
        self._local.close()
