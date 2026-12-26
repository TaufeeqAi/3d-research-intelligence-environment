"""Structured replies from Claude through the Anthropic SDK.

The reply format is enforced by the API itself (``output_format`` with the pydantic schema), so
a reply that does not match surfaces as a validation error and is rejected. Extraction may use
the server-side fallback beta, which lets Anthropic serve the request with another model when
the chosen one is overloaded; the model that answered is recorded on the run.
"""

from decimal import Decimal
from typing import Any

import anthropic
from pydantic import BaseModel, ValidationError

from app.domain.ai.models import ProviderId
from app.domain.ingestion.models import IngestionFailure
from app.infrastructure.llm.chat import (
    ChatReply,
    Effort,
    Stop,
    status_failure,
    timeout_failure,
    unreachable_failure,
    unreadable_failure,
)

# USD per million tokens (input, output). Used for the cost estimate recorded on each run.
PRICES: dict[str, tuple[Decimal, Decimal]] = {
    "claude-opus-5-5": (Decimal(4), Decimal(20)),
    "claude-sonnet-5-5": (Decimal(2), Decimal(10)),
    "claude-haiku-5-5": (Decimal("0.10"), Decimal("0.50")),
    "claude-fable-5-2": (Decimal(8), Decimal(40)),
}
FALLBACK_BETA = "server-side-fallback-2026-07-01"
_STOPS: dict[str | None, Stop] = {
    "end_turn": "end",
    "max_tokens": "max_tokens",
    "refusal": "refusal",
}


def estimate_cost(model: str, input_tokens: int, output_tokens: int) -> Decimal | None:
    price = PRICES.get(model)
    if price is None:
        return None
    return (price[0] * input_tokens + price[1] * output_tokens) / Decimal(1_000_000)


def provider_failure(error: anthropic.AnthropicError) -> IngestionFailure:
    """Map SDK errors onto failure classes. The SDK has already retried transient ones."""
    if isinstance(error, anthropic.APITimeoutError):
        return timeout_failure()
    if isinstance(error, anthropic.APIStatusError):
        return status_failure(error.status_code, error.request_id)
    return unreachable_failure()


_NOT_A_MESSAGE = (
    AssertionError, AttributeError, LookupError, RuntimeError, TypeError, ValueError,
)  # fmt: skip


def _final_message(stream: Any) -> Any:
    """The whole message, or a provider failure when what arrives is not a message stream.

    The SDK builds the message from events without checking them: an error page or a damaged
    event surfaces as whatever the building code trips over.
    """
    try:
        return stream.get_final_message()
    except anthropic.AnthropicError, ValidationError:
        raise
    except _NOT_A_MESSAGE as error:
        raise unreadable_failure() from error


class AnthropicChat:
    def __init__(
        self,
        client: anthropic.Anthropic,
        model: str,
        *,
        beta: bool = False,
        use_fallbacks: bool = False,
    ) -> None:
        self._client = client
        self._model = model
        # The fallback option exists only on the beta endpoint.
        self._beta = beta or use_fallbacks
        self._use_fallbacks = use_fallbacks

    @property
    def provider(self) -> ProviderId:
        return ProviderId.ANTHROPIC

    @property
    def model(self) -> str:
        return self._model

    def settings(self, *, effort: Effort, max_output_tokens: int) -> dict[str, Any]:
        return {"effort": effort, "max_output_tokens": max_output_tokens}

    def structured(
        self,
        system: str,
        user: str,
        schema: type[BaseModel],
        *,
        max_output_tokens: int,
        effort: Effort,
        cache_system: bool = False,
    ) -> ChatReply:
        request: dict[str, Any] = {
            "model": self._model,
            "max_tokens": max_output_tokens,
            "system": (
                [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]
                if cache_system
                else system
            ),
            "messages": [{"role": "user", "content": user}],
            "output_config": {"effort": effort},
            "output_format": schema,
        }
        if self._use_fallbacks:
            request["betas"] = [FALLBACK_BETA]
            request["fallbacks"] = "default"
        messages = self._client.beta.messages if self._beta else self._client.messages
        try:
            with messages.stream(**request) as stream:
                message = _final_message(stream)
        except anthropic.AnthropicError as error:
            raise provider_failure(error) from error
        except ValidationError:
            return ChatReply(
                parsed=None, stop="end", input_tokens=0, output_tokens=0, model=self._model,
                malformed=True, stop_detail="malformed",
            )  # fmt: skip

        usage = message.usage
        input_tokens = usage.input_tokens + (usage.cache_read_input_tokens or 0) + (
            usage.cache_creation_input_tokens or 0)  # fmt: skip
        parsed = message.parsed_output
        return ChatReply(
            parsed=parsed if isinstance(parsed, schema) else None,
            stop=_STOPS.get(message.stop_reason, "other"),
            input_tokens=input_tokens,
            output_tokens=usage.output_tokens,
            model=message.model,
            request_id=stream.request_id,
            stop_detail=str(message.stop_reason),
        )
