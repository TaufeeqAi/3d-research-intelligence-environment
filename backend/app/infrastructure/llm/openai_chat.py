"""Structured replies through the OpenAI chat completions API and the services that copy it.

OpenAI, Gemini, Groq, OpenRouter, Together, Mistral, DeepSeek, Cerebras, Hugging Face, Ollama
and self-hosted servers all accept this request shape, but they differ in how a JSON reply is
asked for. So the JSON Schema always goes into the instructions as well, the request names the
strictest response format the provider is known to take, and when a provider refuses that
format the request is repeated once with a looser one. Either way the reply is validated
against the schema by code: a reply that does not match is rejected, never repaired.
"""

import json
import re
from typing import Any

import openai
from pydantic import BaseModel, ValidationError

from app.domain.ai.models import PROVIDERS, JsonMode, ProviderId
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

REPLY_FORMAT = """Reply with exactly one JSON object and nothing else: no prose, no Markdown. \
The object must match this JSON Schema:
{schema}"""
_STOPS: dict[str | None, Stop] = {
    "stop": "end",
    "eos": "end",
    "end_turn": "end",
    None: "end",
    "length": "max_tokens",
    "max_tokens": "max_tokens",
    "content_filter": "refusal",
}
_THINKING = re.compile(r"^\s*<think>.*?</think>\s*", re.DOTALL)
_FENCED = re.compile(r"^\s*```(?:json)?\s*(.*?)\s*```\s*$", re.DOTALL | re.IGNORECASE)
_SCHEMA_NAME = re.compile(r"[^A-Za-z0-9_-]")
# Words providers use when they refuse a response format.
_FORMAT_WORDS = ("response_format", "json_schema", "json_object", "json mode", "structured")


def openai_failure(error: openai.OpenAIError) -> IngestionFailure:
    """Map SDK errors onto failure classes. The SDK has already retried transient ones."""
    if isinstance(error, openai.APITimeoutError):
        return timeout_failure()
    if isinstance(error, openai.APIStatusError):
        return status_failure(error.status_code, error.request_id)
    return unreachable_failure()


def json_text(content: str) -> str:
    """The JSON of a reply without a reasoning block or Markdown fence around it.

    Only wrapping is removed; the JSON itself is never edited.
    """
    text = _THINKING.sub("", content, count=1)
    fenced = _FENCED.match(text)
    return fenced.group(1) if fenced else text.strip()


def _rejects_format(error: openai.BadRequestError) -> bool:
    text = f"{error.message} {json.dumps(error.body, default=str)}".lower()
    return any(word in text for word in _FORMAT_WORDS)


class OpenAICompatibleChat:
    def __init__(
        self,
        client: openai.OpenAI,
        provider: ProviderId,
        model: str,
        *,
        json_mode: JsonMode | None = None,
    ) -> None:
        self._client = client
        self._provider = provider
        self._model = model
        self._json_mode = json_mode or PROVIDERS[provider].json_mode
        # OpenAI's newer models take only max_completion_tokens; other services expect the
        # original name.
        self._token_parameter = (
            "max_completion_tokens" if provider is ProviderId.OPENAI else "max_tokens"
        )

    @property
    def provider(self) -> ProviderId:
        return self._provider

    @property
    def model(self) -> str:
        return self._model

    def settings(self, *, effort: Effort, max_output_tokens: int) -> dict[str, Any]:
        # There is no common effort setting across these services, so none is sent.
        return {"max_output_tokens": max_output_tokens, "json_mode": self._json_mode.value}

    def _formats(self, schema: type[BaseModel]) -> list[dict[str, Any] | None]:
        loose: list[dict[str, Any] | None] = [{"type": "json_object"}, None]
        if self._json_mode is not JsonMode.SCHEMA:
            return loose
        name = _SCHEMA_NAME.sub("", schema.__name__).strip("_")[:64] or "reply"
        strict = {
            "type": "json_schema",
            "json_schema": {"name": name, "schema": schema.model_json_schema(), "strict": False},
        }
        return [strict, *loose]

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
        instructions = f"{system}\n\n" + REPLY_FORMAT.format(
            schema=json.dumps(schema.model_json_schema(), separators=(",", ":"))
        )
        formats = self._formats(schema)
        completion: Any = None
        for index, response_format in enumerate(formats):
            request: dict[str, Any] = {
                "model": self._model,
                "messages": [
                    {"role": "system", "content": instructions},
                    {"role": "user", "content": user},
                ],
                self._token_parameter: max_output_tokens,
            }
            if response_format is not None:
                request["response_format"] = response_format
            try:
                completion = self._client.chat.completions.create(**request)
                break
            except openai.BadRequestError as error:
                if index + 1 < len(formats) and _rejects_format(error):
                    continue
                raise openai_failure(error) from error
            except openai.OpenAIError as error:
                raise openai_failure(error) from error
            except ValueError as error:  # the body says it is JSON and is not
                raise unreadable_failure() from error
        return self._reply(completion, schema)

    def _reply(self, completion: Any, schema: type[BaseModel]) -> ChatReply:
        usage = getattr(completion, "usage", None)
        input_tokens = int(getattr(usage, "prompt_tokens", 0) or 0)
        output_tokens = int(getattr(usage, "completion_tokens", 0) or 0)
        model = str(getattr(completion, "model", None) or self._model)
        request_id = getattr(completion, "_request_id", None)
        choices = getattr(completion, "choices", None) or []
        # The SDK does not check the shape of what it was sent, so this does.
        choice = choices[0] if isinstance(choices, list) and choices else None
        message = getattr(choice, "message", None)
        if choice is None or message is None:
            raise unreadable_failure()
        finish = choice.finish_reason
        stop: Stop = _STOPS.get(finish, "other")
        if getattr(message, "refusal", None):
            stop = "refusal"
        parsed: BaseModel | None = None
        malformed = False
        if stop in ("end", "other"):
            try:
                parsed = schema.model_validate_json(json_text(message.content or ""))
            except ValidationError:
                malformed = True
        return ChatReply(
            parsed=parsed,
            stop=stop,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            model=model,
            request_id=request_id if isinstance(request_id, str) else None,
            malformed=malformed,
            stop_detail=str(finish),
        )
