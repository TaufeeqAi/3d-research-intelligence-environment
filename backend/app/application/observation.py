"""What the services tell an observer about the work they do.

Services do not know how they are watched: they name a step when it starts and note facts about
it while it runs. The OpenTelemetry adapter turns steps into spans and metrics
(``app.infrastructure.observability``); tests and tools that watch nothing use :data:`SILENT`.

Facts are identifiers, counts, states and names from closed vocabularies. Text that a person or
a document wrote must never be a fact (SEC-OB-1); the adapter also drops what it does not know.
"""

from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from enum import StrEnum
from typing import Protocol

type Fact = str | int | float | bool | None

# Where stored work (a job's options, an event's payload) keeps the trace context of the
# request that asked for it.
TRACEPARENT = "traceparent"


class Step(StrEnum):
    """The units of work that are measured and traced."""

    INGESTION_JOB = "ingestion.job"
    INGESTION_STAGE = "ingestion.stage"
    RETRIEVAL = "retrieval"
    RETRIEVAL_PATH = "retrieval.path"
    ANSWER = "answer"
    ANSWER_STEP = "answer.step"
    COMMUNITY_BUILD = "graphrag.build"


class StepRecord(Protocol):
    def note(self, **facts: Fact) -> None:
        """Add facts to the running step. ``outcome`` names how it ended; a step that ends
        with an exception and no outcome is recorded as failed."""
        ...


class Observer(Protocol):
    def step(
        self, step: Step, /, *, follows: str | None = None, **facts: Fact
    ) -> AbstractContextManager[StepRecord]:
        """Watch the work done inside the ``with`` block.

        ``follows`` is the stored trace context (a W3C ``traceparent``) of the request that
        asked for this work, so that work done later by another process joins its trace.
        """
        ...


class _Unrecorded:
    def note(self, **facts: Fact) -> None:
        return None


class SilentObserver:
    """Watches nothing."""

    @contextmanager
    def step(
        self, step: Step, /, *, follows: str | None = None, **facts: Fact
    ) -> Iterator[StepRecord]:
        yield _Unrecorded()


SILENT = SilentObserver()
