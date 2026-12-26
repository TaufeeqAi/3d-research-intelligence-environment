"""Measures every call to a model provider: who, which task, how long, how many tokens.

The task adapters wrap their chat model here, so a call is counted whichever provider serves it
and whoever configured it. A budget refused before any call is made is not a call: it shows as
the failure class of the ingestion stage or answer it stopped.

Being the one way to a model, :class:`MeteredChat` is also where the rules for every call are
kept: it names its task, the task allows it no tools, it draws on the budget of the work it is
part of, and a reply that holds what no answer should is refused whole (SEC-PR-4, SEC-UC-5).

Model names are typed by administrators. In metrics only the names this deployment knows appear
(``Recorder.allow``); the span carries the name as configured.
"""

import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, replace
from typing import Any

from opentelemetry import trace
from opentelemetry.trace import SpanKind, Status, StatusCode
from pydantic import BaseModel

from app.core import metrics
from app.core.metrics import Recorder, recorder
from app.domain.ai.budget import TokenBudget
from app.domain.ai.models import ALLOWED_TOOLS, ModelTask, ProviderId
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.llm.anthropic_chat import estimate_cost
from app.infrastructure.llm.chat import ChatModel, ChatReply, Effort
from app.infrastructure.llm.prompting import decoded

EMBEDDING = "embedding"
EMBEDDING_SERVICE = "embedding_service"
# Set by the provider SDKs on every request: how often it has been sent before.
_RETRY_HEADER = "x-stainless-retry-count"


@dataclass(slots=True)
class ModelCall:
    """One call in progress; its outcome is ``ok`` unless something says otherwise."""

    provider: str
    model: str
    task: str
    outcome: str = "ok"
    input_tokens: int = 0
    output_tokens: int = 0
    cost_usd: float = 0.0


_current: ContextVar[ModelCall | None] = ContextVar("current_model_call", default=None)


@contextmanager
def measured_call(
    provider: str,
    model: str,
    task: str,
    *,
    measurements: Recorder = recorder,
    clock: Callable[[], float] = time.perf_counter,
) -> Iterator[ModelCall]:
    call = ModelCall(provider, model, task)
    token = _current.set(call)
    started = clock()
    with trace.get_tracer("app").start_as_current_span(
        "model.call", kind=SpanKind.CLIENT, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield call
        except IngestionFailure as failure:
            call.outcome = {
                FailureClass.TIMEOUT: "timeout",
                FailureClass.BUDGET_EXCEEDED: "budget_exceeded",
            }.get(failure.failure_class, "provider_error")
            raise
        except Exception:
            call.outcome = "provider_error"
            raise
        finally:
            _current.reset(token)
            who = {"provider": provider, "task": task}
            measurements.observe(
                metrics.MODEL_SECONDS, clock() - started, model=model, outcome=call.outcome, **who
            )
            for direction, amount in (("input", call.input_tokens), ("output", call.output_tokens)):
                measurements.add(
                    metrics.MODEL_TOKENS, amount, model=model, direction=direction, **who
                )
            measurements.add(metrics.MODEL_COST, call.cost_usd, model=model, **who)
            span.set_attributes(
                {
                    "research.provider": provider,
                    "research.model": model,
                    "research.task": task,
                    "research.outcome": call.outcome,
                    "research.input_tokens": call.input_tokens,
                    "research.output_tokens": call.output_tokens,
                }
            )
            if call.outcome != "ok":
                span.set_status(Status(StatusCode.ERROR))


def count_retry(request: Any) -> None:
    """HTTP client hook: counts a request that a provider SDK is sending again."""
    call = _current.get()
    if call is not None and request.headers.get(_RETRY_HEADER, "0") != "0":
        recorder.add(metrics.MODEL_RETRIES, provider=call.provider, task=call.task)


def _outcome(reply: ChatReply) -> str:
    if reply.malformed:
        return "malformed"
    return {"max_tokens": "budget_exceeded", "refusal": "declined"}.get(reply.stop, "ok")


class MeteredChat:
    """A chat model whose calls are measured, limited and checked for one task."""

    def __init__(self, chat: ChatModel, task: ModelTask) -> None:
        if ALLOWED_TOOLS[task]:
            # A ChatModel has no way to offer a tool, and no reviewed task needs one.
            raise NotImplementedError(f"tools are not supported (task {task.value})")
        self._chat = chat
        self._task = task

    @property
    def provider(self) -> ProviderId:
        return self._chat.provider

    @property
    def model(self) -> str:
        return self._chat.model

    def settings(self, *, effort: Effort, max_output_tokens: int) -> dict[str, Any]:
        return self._chat.settings(effort=effort, max_output_tokens=max_output_tokens)

    def structured(
        self,
        system: str,
        user: str,
        schema: type[BaseModel],
        *,
        max_output_tokens: int,
        effort: Effort,
        budget: TokenBudget,
        cache_system: bool = False,
    ) -> ChatReply:
        """Raises IngestionFailure when the provider fails, or when the call would cost more
        than the budget has left (then nothing is sent) or did cost more."""
        estimate = budget.reserve(len(system) + len(user), max_output_tokens)
        reply = self._call(
            system, user, schema, max_output_tokens=max_output_tokens, effort=effort,
            cache_system=cache_system,
        )  # fmt: skip
        # Some services do not say what a call cost, and a budget that counts nothing is none.
        budget.spend(reply.input_tokens + reply.output_tokens or estimate)
        budget.check()
        return reply

    def _call(
        self,
        system: str,
        user: str,
        schema: type[BaseModel],
        *,
        max_output_tokens: int,
        effort: Effort,
        cache_system: bool,
    ) -> ChatReply:
        with measured_call(self.provider.value, self.model, self._task.value) as call:
            reply = self._chat.structured(
                system,
                user,
                schema,
                max_output_tokens=max_output_tokens,
                effort=effort,
                cache_system=cache_system,
            )
            if reply.parsed is not None:
                parsed = decoded(reply.parsed)
                reply = replace(reply, parsed=parsed, malformed=parsed is None)
            call.outcome = _outcome(reply)
            call.input_tokens = reply.input_tokens
            call.output_tokens = reply.output_tokens
            if self.provider is ProviderId.ANTHROPIC:
                cost = estimate_cost(reply.model, reply.input_tokens, reply.output_tokens)
                call.cost_usd = float(cost) if cost is not None else 0.0
            return reply
