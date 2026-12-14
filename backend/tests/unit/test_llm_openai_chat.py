"""The chat adapter for OpenAI and the services that copy its API, against a stand-in client."""

import json
from typing import Any, cast

import httpx2
import openai
import pytest
from pydantic import BaseModel, ConfigDict

from app.domain.ai.models import JsonMode, ProviderId
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.llm.openai_chat import OpenAICompatibleChat, json_text
from tests.support.openai_fake import FakeOpenAI, completion, status_error


class _Reply(BaseModel):
    model_config = ConfigDict(extra="forbid")
    answer: str
    count: int


REPLY = '{"answer": "yes", "count": 2}'


def _chat(
    client: FakeOpenAI, provider: ProviderId, model: str, **options: Any
) -> OpenAICompatibleChat:
    return OpenAICompatibleChat(cast(openai.OpenAI, client), provider, model, **options)


def _ask(chat: OpenAICompatibleChat) -> Any:
    return chat.structured(
        "You answer.", "<data>question</data>", _Reply, max_output_tokens=500, effort="high"
    )


def test_openai_gets_the_schema_as_its_response_format() -> None:
    client = FakeOpenAI(replies=[completion(REPLY, model="gpt-x")])
    reply = _ask(_chat(client, ProviderId.OPENAI, "gpt-x"))

    assert reply.parsed == _Reply(answer="yes", count=2)
    assert (reply.stop, reply.malformed) == ("end", False)
    assert (reply.input_tokens, reply.output_tokens) == (1200, 300)
    assert (reply.model, reply.request_id) == ("gpt-x", "req_openai")
    [request] = client.completions.calls
    assert request["response_format"]["type"] == "json_schema"
    assert request["response_format"]["json_schema"]["name"] == "Reply"
    assert request["response_format"]["json_schema"]["strict"] is False
    assert request["max_completion_tokens"] == 500
    assert "max_tokens" not in request
    # No common effort setting exists across these services, so none is sent.
    assert "reasoning_effort" not in request
    system, user = request["messages"]
    assert system["role"] == "system"
    assert system["content"].startswith("You answer.")
    # The schema is in the instructions too, for services that ignore the response format.
    assert '"answer"' in system["content"]
    assert user == {"role": "user", "content": "<data>question</data>"}


def test_other_services_get_json_mode_and_max_tokens() -> None:
    client = FakeOpenAI(replies=[completion(REPLY)])
    _ask(_chat(client, ProviderId.GROQ, "llama-3.3-70b-versatile"))
    [request] = client.completions.calls
    assert request["response_format"] == {"type": "json_object"}
    assert request["max_tokens"] == 500
    assert "max_completion_tokens" not in request


def test_a_refused_response_format_is_retried_with_looser_ones() -> None:
    refused = status_error(400, "response_format json_schema is not supported by this model")
    still = status_error(400, "json_object mode is not available")
    client = FakeOpenAI(replies=[refused, still, completion(REPLY)])
    chat = _chat(client, ProviderId.OPENROUTER, "some/model")
    reply = _ask(chat)
    assert reply.parsed is not None
    formats = [call.get("response_format") for call in client.completions.calls]
    assert [f["type"] if f else None for f in formats] == ["json_schema", "json_object", None]


def test_another_bad_request_is_not_retried() -> None:
    client = FakeOpenAI(replies=[status_error(400, "messages must not be empty")])
    with pytest.raises(IngestionFailure) as raised:
        _ask(_chat(client, ProviderId.GROQ, "m"))
    assert raised.value.failure_class is FailureClass.PROVIDER_ERROR
    assert len(client.completions.calls) == 1


def test_a_reasoning_block_and_a_fence_around_the_json_are_removed() -> None:
    content = '<think>Let me count.</think>\n```json\n{"answer": "yes", "count": 2}\n```'
    client = FakeOpenAI(replies=[completion(content)])
    reply = _ask(_chat(client, ProviderId.GROQ, "qwen"))
    assert reply.parsed == _Reply(answer="yes", count=2)
    assert json_text('  {"a": 1}  ') == '{"a": 1}'


@pytest.mark.parametrize(
    "content",
    [
        "Sure! Here is the answer: yes",
        '{"answer": "yes"}',
        '{"answer": "yes", "count": 2, "extra": true}',
        json.dumps({"answer": "yes", "count": "two"}),
    ],
)
def test_a_reply_that_does_not_match_the_schema_is_rejected_not_repaired(content: str) -> None:
    client = FakeOpenAI(replies=[completion(content)])
    reply = _ask(_chat(client, ProviderId.GROQ, "m"))
    assert reply.parsed is None
    assert reply.malformed is True


@pytest.mark.parametrize(
    ("finish_reason", "stop", "malformed"),
    [
        ("stop", "end", False),
        ("length", "max_tokens", False),
        ("content_filter", "refusal", False),
    ],
)
def test_finish_reasons_are_mapped(finish_reason: str, stop: str, malformed: bool) -> None:
    content = REPLY if stop == "end" else '{"answer": "ye'
    client = FakeOpenAI(replies=[completion(content, finish_reason=finish_reason)])
    reply = _ask(_chat(client, ProviderId.GROQ, "m"))
    assert (reply.stop, reply.malformed) == (stop, malformed)
    assert reply.stop_detail == finish_reason


def test_a_refusal_field_counts_as_a_refusal() -> None:
    client = FakeOpenAI(replies=[completion(None, refusal="I can't help with that.")])
    reply = _ask(_chat(client, ProviderId.OPENAI, "gpt-x"))
    assert reply.stop == "refusal"
    assert reply.parsed is None


@pytest.mark.parametrize(
    ("error", "failure_class", "message"),
    [
        (status_error(401), FailureClass.PROVIDER_ERROR, "the provider rejected the key (401)"),
        (status_error(404), FailureClass.PROVIDER_ERROR, "the model was not found (404)"),
        (
            status_error(429),
            FailureClass.PROVIDER_ERROR,
            "the provider's rate limit or quota was reached (429)",
        ),
        (status_error(502), FailureClass.PROVIDER_ERROR, "the model provider returned 502"),
        (
            openai.APITimeoutError(request=httpx2.Request("POST", "https://api.invalid")),
            FailureClass.TIMEOUT,
            "the model provider timed out",
        ),
        (
            openai.APIConnectionError(request=httpx2.Request("POST", "https://api.invalid")),
            FailureClass.PROVIDER_ERROR,
            "the model provider could not be reached",
        ),
    ],
)
def test_provider_errors_are_classified(
    error: Exception, failure_class: FailureClass, message: str
) -> None:
    client = FakeOpenAI(replies=[error])
    with pytest.raises(IngestionFailure) as raised:
        _ask(_chat(client, ProviderId.MISTRAL, "m"))
    assert raised.value.failure_class is failure_class
    assert raised.value.detail == message


def test_the_json_mode_can_be_chosen_per_model() -> None:
    client = FakeOpenAI(replies=[completion(REPLY)])
    chat = _chat(client, ProviderId.GROQ, "m", json_mode=JsonMode.SCHEMA)
    _ask(chat)
    assert client.completions.calls[0]["response_format"]["type"] == "json_schema"
    assert chat.settings(effort="high", max_output_tokens=10) == {
        "max_output_tokens": 10,
        "json_mode": "json_schema",
    }
