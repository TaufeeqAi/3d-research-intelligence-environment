"""Readiness: is this process able to serve requests that need its dependencies?"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol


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

    @property
    def ready(self) -> bool:
        return all(self.checks.values())


class ReadinessService:
    def __init__(self, probes: Sequence[DependencyProbe]) -> None:
        self._probes = tuple(probes)

    def run(self) -> ReadinessReport:
        return ReadinessReport(checks={probe.name: probe.check() for probe in self._probes})
