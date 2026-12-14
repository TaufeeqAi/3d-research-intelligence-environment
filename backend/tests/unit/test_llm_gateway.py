"""The provider gateway: which base URLs may be called, and how model lists and keys are read.

Every provider is a stand-in, so no request leaves the machine.
"""

from collections.abc import Iterable
from types import SimpleNamespace
from typing import Any, cast
from uuid import uuid4

import anthropic
import httpx2
import openai
import pytest

from app.application.ports import ModelEndpoint
from app.domain.ai.models import PROVIDERS, ProviderCheckFailed, ProviderId
from app.domain.common.errors import InvalidInputError
from app.infrastructure.llm.gateway import HttpProviderGateway
from tests.support.openai_fake import FakeOpenAI, model_item, status_error


def _resolver(*addresses: str) -> Any:
    def resolve(host: str, port: int) -> Iterable[str]:
        return list(addresses)

    return resolve


def _never_resolve(host: str, port: int) -> Iterable[str]:
    raise AssertionError("the host should not be resolved")


def _gateway(
    *,
    allow_private: bool = False,
    client: FakeOpenAI | None = None,
    anthropic_client: Any = None,
    addresses: tuple[str, ...] = ("93.184.216.34",),
    clock: list[float] | None = None,
) -> HttpProviderGateway:
    now = clock if clock is not None else [0.0]
    return HttpProviderGateway(
        allow_private=allow_private,
        anthropic_clients=lambda key, timeout: anthropic_client,
        openai_clients=lambda base, key, timeout: cast(openai.OpenAI, client),
        resolver=_resolver(*addresses),
        clock=lambda: now[0],
    )


# ---------------------------------------------------------------------------- base URLs
def test_a_fixed_provider_keeps_its_own_address_whatever_is_given() -> None:
    gateway = _gateway()
    assert gateway.check_base_url(ProviderId.GROQ, "http://10.0.0.5/v1") == (
        PROVIDERS[ProviderId.GROQ].base_url
    )
    assert gateway.check_base_url(ProviderId.ANTHROPIC, "https://elsewhere") is None


def test_a_custom_endpoint_needs_an_address() -> None:
    with pytest.raises(InvalidInputError, match="needs a base URL"):
        _gateway().check_base_url(ProviderId.OPENAI_COMPATIBLE, "  ")


def test_a_public_https_address_is_accepted_and_normalized() -> None:
    url = _gateway().check_base_url(ProviderId.OPENAI_COMPATIBLE, " https://llm.example.com/v1/ ")
    assert url == "https://llm.example.com/v1"


@pytest.mark.parametrize(
    "address",
    ["10.0.0.5", "127.0.0.1", "169.254.169.254", "192.168.1.20", "::1", "::ffff:127.0.0.1"],
)
def test_a_name_that_resolves_to_a_private_address_is_refused(address: str) -> None:
    gateway = _gateway(addresses=("93.184.216.34", address))
    with pytest.raises(InvalidInputError, match="private or local address"):
        gateway.check_base_url(ProviderId.OPENAI_COMPATIBLE, "https://llm.example.com/v1")


@pytest.mark.parametrize(
    ("url", "message"),
    [
        ("http://llm.example.com/v1", "https only"),
        ("ftp://llm.example.com/v1", "http or https"),
        ("https://user:secret@llm.example.com/v1", "user name or password"),
        ("https://llm.example.com/v1?key=1", "query"),
    ],
)
def test_unsafe_addresses_are_refused_on_a_hosted_server(url: str, message: str) -> None:
    with pytest.raises(InvalidInputError, match=message):
        _gateway().check_base_url(ProviderId.OPENAI_COMPATIBLE, url)


def test_a_local_deployment_may_call_a_model_on_the_same_machine() -> None:
    gateway = HttpProviderGateway(allow_private=True, resolver=_never_resolve)
    assert gateway.check_base_url(ProviderId.OLLAMA, None) == "http://127.0.0.1:11434/v1"
    assert (
        gateway.check_base_url(ProviderId.OPENAI_COMPATIBLE, "http://localhost:8000/v1/")
        == "http://localhost:8000/v1"
    )


def test_the_local_ollama_address_is_refused_on_a_hosted_server() -> None:
    with pytest.raises(InvalidInputError, match="https only"):
        _gateway().check_base_url(ProviderId.OLLAMA, None)


# ------------------------------------------------------------------------------ models
def _endpoint(provider: ProviderId, **fields: Any) -> ModelEndpoint:
    return ModelEndpoint(
        provider=provider,
        base_url=fields.pop("base_url", PROVIDERS[provider].base_url),
        api_key=fields.pop("api_key", "sk-test-key-0123456789"),  # gitleaks:allow
        **fields,
    )


def test_models_are_listed_sorted_with_free_ones_marked() -> None:
    client = FakeOpenAI(
        models_list=[
            model_item("z-ai/model", pricing={"prompt": "0.000001", "completion": "0.000002"}),
            model_item("meta/llama:free", context_length=131072),
            model_item("qwen/qwen3", name="Qwen 3", pricing={"prompt": "0", "completion": "0"}),
        ]
    )
    models = _gateway(client=client).list_models(_endpoint(ProviderId.OPENROUTER))
    assert [(m.id, m.free) for m in models] == [
        ("meta/llama:free", True),
        ("qwen/qwen3", True),
        ("z-ai/model", False),
    ]
    assert models[0].context_window == 131072
    assert models[1].name == "Qwen 3"
    # OpenRouter lists models without a key, so the key is checked on its own.
    assert client.gets == ["/key"]


def test_gemini_names_lose_their_prefix() -> None:
    client = FakeOpenAI(models_list=[model_item("models/gemini-flash")])
    models = _gateway(client=client).list_models(_endpoint(ProviderId.GEMINI))
    assert [m.id for m in models] == ["gemini-flash"]
    assert client.gets == []


def test_local_models_are_free() -> None:
    client = FakeOpenAI(models_list=[model_item("llama3.2")])
    gateway = _gateway(client=client, allow_private=True)
    models = gateway.list_models(_endpoint(ProviderId.OLLAMA, api_key=None))
    assert [(m.id, m.free) for m in models] == [("llama3.2", True)]


@pytest.mark.parametrize("status", [401, 403])
def test_a_refused_key_is_reported_as_rejected(status: int) -> None:
    client = FakeOpenAI(models_list=status_error(status))
    with pytest.raises(ProviderCheckFailed) as raised:
        _gateway(client=client).list_models(_endpoint(ProviderId.GROQ))
    assert raised.value.rejected is True
    assert raised.value.detail == "Groq rejected the key"


def test_an_openrouter_key_that_fails_its_own_check_is_rejected() -> None:
    client = FakeOpenAI(models_list=[model_item("a:free")], key_check=status_error(401))
    with pytest.raises(ProviderCheckFailed) as raised:
        _gateway(client=client).list_models(_endpoint(ProviderId.OPENROUTER))
    assert raised.value.rejected is True


def test_an_unreachable_provider_is_not_a_rejected_key() -> None:
    error = openai.APIConnectionError(request=httpx2.Request("GET", "https://api.invalid"))
    client = FakeOpenAI(models_list=error)
    with pytest.raises(ProviderCheckFailed) as raised:
        _gateway(client=client).list_models(_endpoint(ProviderId.MISTRAL))
    assert raised.value.rejected is False
    assert "could not be reached" in raised.value.detail


def test_anthropic_models_are_listed_through_its_sdk() -> None:
    items = [SimpleNamespace(id="claude-sonnet-5-5", display_name="Claude Sonnet 5.5")]
    fake = SimpleNamespace(models=SimpleNamespace(list=lambda: items))
    models = _gateway(anthropic_client=fake).list_models(_endpoint(ProviderId.ANTHROPIC))
    assert [(m.id, m.name) for m in models] == [("claude-sonnet-5-5", "Claude Sonnet 5.5")]


def test_a_refused_anthropic_key_is_rejected() -> None:
    response = httpx2.Response(401, request=httpx2.Request("GET", "https://api.invalid"))
    error = anthropic.AuthenticationError("bad key", response=response, body=None)

    def refuse() -> list[Any]:
        raise error

    fake = SimpleNamespace(models=SimpleNamespace(list=refuse))
    with pytest.raises(ProviderCheckFailed) as raised:
        _gateway(anthropic_client=fake).list_models(_endpoint(ProviderId.ANTHROPIC))
    assert raised.value.rejected is True


def test_model_lists_of_a_stored_key_are_cached_until_the_key_changes() -> None:
    client = FakeOpenAI(models_list=[model_item("m")])
    clock = [0.0]
    gateway = _gateway(client=client, clock=clock)
    credential = uuid4()
    endpoint = _endpoint(ProviderId.GROQ, credential_id=credential, version=1)
    gateway.list_models(endpoint)
    gateway.list_models(endpoint)
    assert client.models.calls == 1
    gateway.list_models(_endpoint(ProviderId.GROQ, credential_id=credential, version=2))
    assert client.models.calls == 2
    clock[0] = 601.0
    gateway.list_models(endpoint)
    assert client.models.calls == 3


def test_a_key_that_is_not_stored_is_never_cached() -> None:
    client = FakeOpenAI(models_list=[model_item("m")])
    gateway = _gateway(client=client)
    gateway.list_models(_endpoint(ProviderId.GROQ))
    gateway.list_models(_endpoint(ProviderId.GROQ))
    assert client.models.calls == 2
