"""A stand-in for the OpenAI client: scripted completions and model lists, and a record of what
was sent. No request leaves the machine."""

from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any

import httpx2
import openai


@dataclass
class FakeCompletions:
    replies: list[Any]
    calls: list[dict[str, Any]] = field(default_factory=list)

    def create(self, **request: Any) -> Any:
        self.calls.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply


@dataclass
class FakeModels:
    items: list[Any] | Exception
    calls: int = 0

    def list(self) -> list[Any]:
        self.calls += 1
        if isinstance(self.items, Exception):
            raise self.items
        return list(self.items)


@dataclass
class FakeOpenAI:
    """Enough of ``openai.OpenAI`` for the chat adapter and the gateway."""

    replies: list[Any] = field(default_factory=list)
    models_list: list[Any] | Exception = field(default_factory=list)
    key_check: Exception | None = None
    gets: list[str] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.completions = FakeCompletions(self.replies)
        self.chat = SimpleNamespace(completions=self.completions)
        self.models = FakeModels(self.models_list)

    def get(self, path: str, *, cast_to: Any) -> Any:
        self.gets.append(path)
        if self.key_check is not None:
            raise self.key_check
        return {"data": {}}


def completion(
    content: str | None,
    *,
    finish_reason: str | None = "stop",
    prompt_tokens: int = 1200,
    completion_tokens: int = 300,
    model: str = "llama-3.3-70b-versatile",
    refusal: str | None = None,
) -> Any:
    reply = SimpleNamespace(
        choices=[
            SimpleNamespace(
                finish_reason=finish_reason,
                message=SimpleNamespace(content=content, refusal=refusal),
            )
        ],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
        model=model,
    )
    reply._request_id = "req_openai"
    return reply


def status_error(status: int, message: str = "error") -> openai.APIStatusError:
    response = httpx2.Response(
        status,
        request=httpx2.Request("POST", "https://api.invalid/v1/chat/completions"),
        headers={"x-request-id": "req_failed"},
    )
    body = {"error": {"message": message}}
    kinds: dict[int, type[openai.APIStatusError]] = {
        400: openai.BadRequestError,
        401: openai.AuthenticationError,
        403: openai.PermissionDeniedError,
        404: openai.NotFoundError,
        429: openai.RateLimitError,
    }
    return kinds.get(status, openai.APIStatusError)(message, response=response, body=body)


def model_item(model_id: str, **extra: Any) -> Any:
    return SimpleNamespace(id=model_id, model_extra=extra)
