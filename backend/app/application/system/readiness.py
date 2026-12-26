"""Readiness: is this process able to serve requests that need its dependencies?

The answer has to be quick above all during an outage, when a dependency may not refuse a
connection but simply never answer. So every probe runs on its own thread, and one that has not
answered by the deadline counts as unavailable. Its thread is left to finish on its own. Callers
that ask at the same time share one attempt, and how many unanswered attempts may be left behind
is limited, so checks that arrive during a long outage do not pile up.
"""

import logging
import threading
import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass, field
from typing import Protocol

logger = logging.getLogger(__name__)

DEADLINE_SECONDS = 3.0
# Attempts per dependency that may be left waiting for an answer. More than one, so that a check
# after the dependency came back does not depend on an attempt that is still stuck.
_MAX_UNANSWERED = 3


class DependencyProbe(Protocol):
    """Port implemented by infrastructure adapters (database, index, object storage, ...)."""

    @property
    def name(self) -> str: ...

    def check(self) -> bool:
        """Return True when the dependency answers; must not raise."""
        ...


@dataclass(frozen=True)
class ReadinessReport:
    checks: dict[str, bool]
    optional: frozenset[str] = frozenset()

    @property
    def ready(self) -> bool:
        return all(ok for name, ok in self.checks.items() if name not in self.optional)


@dataclass(frozen=True)
class CallableProbe:
    """A probe made from a function that says whether a dependency answers."""

    name: str
    answers: Callable[[], bool]

    def check(self) -> bool:
        return self.answers()


@dataclass
class _Attempt:
    started: float
    done: threading.Event = field(default_factory=threading.Event)
    healthy: bool = False


class _BoundedProbe:
    def __init__(self, probe: DependencyProbe, deadline_seconds: float) -> None:
        self.name = probe.name
        self._probe = probe
        self._deadline = deadline_seconds
        self._latest: _Attempt | None = None
        self._unanswered = 0
        self._lock = threading.Lock()

    def start(self) -> _Attempt | None:
        """Join the check in progress or begin one; None when too many are still stuck."""
        now = time.monotonic()
        with self._lock:
            latest = self._latest
            if (
                latest is not None
                and not latest.done.is_set()
                and now - latest.started < self._deadline
            ):
                return latest
            if self._unanswered >= _MAX_UNANSWERED:
                return None
            self._unanswered += 1
            attempt = self._latest = _Attempt(now)
        # A daemon thread, so that one that never returns cannot keep the process from exiting.
        threading.Thread(
            target=self._run, args=(attempt,), name=f"readiness-{self.name}", daemon=True
        ).start()
        return attempt

    def _run(self, attempt: _Attempt) -> None:
        try:
            attempt.healthy = self._probe.check()
        except Exception:
            logger.exception("readiness.probe_failed dependency=%s", self.name)
        finally:
            with self._lock:
                self._unanswered -= 1
            attempt.done.set()


class ReadinessService:
    """``optional`` names dependencies that are checked and reported, but without which the
    process still serves most requests. Every process shares them, so if one of them made a
    process unready, a load balancer would take all of them away and turn a part that is missing
    into an outage of the whole."""

    def __init__(
        self,
        probes: Sequence[DependencyProbe],
        *,
        optional: Collection[str] = (),
        deadline_seconds: float = DEADLINE_SECONDS,
        keep_seconds: float = 0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        """``keep_seconds``: how long a report is given again. Anybody may ask for readiness, as
        often as they like, and every check asks each dependency."""
        self._probes = tuple(_BoundedProbe(probe, deadline_seconds) for probe in probes)
        self._optional = frozenset(optional)
        self._deadline = deadline_seconds
        self._keep_seconds = keep_seconds
        self._clock = clock
        self._checking = threading.Lock()
        self._last: tuple[float, ReadinessReport] | None = None

    def _check(self) -> ReadinessReport:
        """Check every dependency at the same time, within one deadline."""
        attempts = [(probe.name, probe.start()) for probe in self._probes]
        end = time.monotonic() + self._deadline
        checks: dict[str, bool] = {}
        for name, attempt in attempts:
            answered = attempt is not None and attempt.done.wait(max(end - time.monotonic(), 0))
            if not answered:
                logger.warning("readiness.no_answer dependency=%s", name)
            checks[name] = answered and attempt is not None and attempt.healthy
        return ReadinessReport(checks, self._optional)

    def _is_fresh(self, last: tuple[float, ReadinessReport]) -> bool:
        return self._clock() - last[0] < self._keep_seconds

    def run(self) -> ReadinessReport:
        if not self._keep_seconds:
            return self._check()
        last = self._last
        if last is not None:
            # While one request checks, others get the report before this one: a dependency
            # that hangs must not take a thread for every request that asks about it.
            if self._is_fresh(last) or not self._checking.acquire(blocking=False):
                return last[1]
        else:
            self._checking.acquire()
        try:
            last = self._last
            if last is not None and self._is_fresh(last):
                return last[1]
            report = self._check()
            self._last = (self._clock(), report)
            return report
        finally:
            self._checking.release()
