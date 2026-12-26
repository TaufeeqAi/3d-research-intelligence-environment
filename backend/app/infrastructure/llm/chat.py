"""One structured reply from a model, whichever provider serves it.

A task adapter gives the instructions, the user content (untrusted document text inside a
delimited data block) and a pydantic schema. The chat model returns the reply parsed against
that schema, or nothing when the reply does not match it: a malformed reply is rejected, never
repaired by guessing (SEC-UC-5). Whatever the reply says is still checked by code afterwards
(quotations located, numbers compared) before anything counts as evidence.
"""

from dataclasses import dataclass
from typing import Any, Literal, Protocol

from pydantic import BaseModel

from app.domain.ai.models import ProviderId
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass

Stop = Literal["end", "max_tokens", "refusal", "other"]
Effort = Literal["low", "medium", "high", "xhigh", "max"]


@dataclass(frozen=True, slots=True)
class ChatReply:
    # None when the reply did not end normally or did not match the schema.
    parsed: BaseModel | None
    stop: Stop
    input_tokens: int
    output_tokens: int
    # The model that answered, as the provider reports it.
    model: str
    request_id: str | None = None
    # The reply ended normally but does not match the schema.
    malformed: bool = False
    # The provider's own word for why the reply ended, for messages.
    stop_detail: str = ""


class ChatModel(Protocol):
    @property
    def provider(self) -> ProviderId: ...
    @property
    def model(self) -> str: ...
    def settings(self, *, effort: Effort, max_output_tokens: int) -> dict[str, Any]:
        """The request settings recorded in an adapter's identity (and so in its config
        hash): only those this provider actually uses."""
        ...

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
        """Raises IngestionFailure with a failure class when the provider fails."""
        ...


_STATUS_MESSAGES: dict[int, str] = {
    401: "the provider rejected the key",
    403: "the provider rejected the key",
    404: "the model was not found",
    413: "the request is too large for this model or plan",
    429: "the provider's rate limit or quota was reached",
}


def status_failure(status: int, request_id: str | None) -> IngestionFailure:
    """A provider answered with an error status. The SDK has already retried transient ones."""
    if status < 400:  # the answer had started when the provider reported an error in it
        return IngestionFailure(
            FailureClass.PROVIDER_ERROR,
            "the model provider reported an error while answering",
            request_id=request_id,
        )
    message = _STATUS_MESSAGES.get(status)
    text = f"{message} ({status})" if message else f"the model provider returned {status}"
    return IngestionFailure(FailureClass.PROVIDER_ERROR, text, request_id=request_id)


def timeout_failure() -> IngestionFailure:
    return IngestionFailure(FailureClass.TIMEOUT, "the model provider timed out")


def unreachable_failure() -> IngestionFailure:
    return IngestionFailure(FailureClass.PROVIDER_ERROR, "the model provider could not be reached")


def unreadable_failure() -> IngestionFailure:
    """The provider answered with something that is not an answer of its API: an error page of
    a proxy, a cut-off body, JSON of another shape. Unlike a reply that does not match the
    requested schema, this says nothing about the model, and another attempt may work."""
    return IngestionFailure(
        FailureClass.PROVIDER_ERROR, "the model provider sent an answer that cannot be read"
    )


def prompt_name(provider: ProviderId, base: str) -> str:
    """Prompts written for Claude first keep their recorded names; the same prompts sent to
    another provider are recorded without the prefix."""
    return f"claude-{base}" if provider is ProviderId.ANTHROPIC else base
