"""The adapter factory: one shared client per endpoint and key version, and the right chat
adapter for each provider. Every provider is a stand-in."""

from typing import Any, cast
from uuid import uuid4

import anthropic
import openai

from app.application.ports import ModelEndpoint
from app.domain.ai.models import PROVIDERS, ProviderId
from app.domain.extraction.schema import PaperExtraction
from app.infrastructure.llm.factory import ProviderAdapterFactory
from app.infrastructure.parsing.pdf import PdfLayoutParser
from tests.support.claude import fake_client
from tests.support.openai_fake import FakeOpenAI, completion
from tests.support.pdf import sample_paper

EXTRACTION = PaperExtraction(
    title="WorldSim", research_questions=[], claims=[], entities=[], results=[]
)


class _Clients:
    def __init__(self, replies: list[Any] | None = None) -> None:
        self.replies = replies or []
        self.openai: list[tuple[str, str | None]] = []
        self.anthropic: list[str | None] = []
        self.last: FakeOpenAI | None = None

    def make_openai(self, base_url: str, api_key: str | None) -> openai.OpenAI:
        self.openai.append((base_url, api_key))
        self.last = FakeOpenAI(replies=self.replies)
        return cast(openai.OpenAI, self.last)

    def make_anthropic(self, api_key: str | None) -> anthropic.Anthropic:
        self.anthropic.append(api_key)
        return cast(anthropic.Anthropic, fake_client([]))


def _factory(clients: _Clients) -> ProviderAdapterFactory:
    return ProviderAdapterFactory(
        anthropic_clients=clients.make_anthropic, openai_clients=clients.make_openai
    )


def _endpoint(provider: ProviderId, **fields: Any) -> ModelEndpoint:
    return ModelEndpoint(
        provider=provider,
        base_url=PROVIDERS[provider].base_url,
        api_key=fields.pop("api_key", "gsk-test-key-0123456789"),  # gitleaks:allow
        **fields,
    )


def test_one_client_is_shared_per_key_version() -> None:
    clients = _Clients()
    factory = _factory(clients)
    credential = uuid4()
    first = _endpoint(ProviderId.GROQ, credential_id=credential, version=1)
    factory.synthesizer(first, "llama")
    factory.counter_judge(first, "qwen")
    assert len(clients.openai) == 1
    # A replaced key has a new version: a new client is built for it.
    factory.synthesizer(_endpoint(ProviderId.GROQ, credential_id=credential, version=2), "llama")
    assert len(clients.openai) == 2
    assert clients.openai[-1] == (PROVIDERS[ProviderId.GROQ].base_url, "gsk-test-key-0123456789")


def test_the_deployment_key_and_a_stored_key_get_separate_clients() -> None:
    clients = _Clients()
    factory = _factory(clients)
    factory.synthesizer(_endpoint(ProviderId.ANTHROPIC, api_key="deployment-key"), "claude")
    factory.synthesizer(_endpoint(ProviderId.ANTHROPIC, credential_id=uuid4()), "claude")
    assert clients.anthropic == ["deployment-key", "gsk-test-key-0123456789"]  # gitleaks:allow


def test_anthropic_endpoints_get_the_claude_adapters() -> None:
    factory = _factory(_Clients())
    endpoint = _endpoint(ProviderId.ANTHROPIC)
    identity = factory.extractor(endpoint, "claude-opus-5-5").identity
    assert (identity.provider, identity.prompt_name) == ("anthropic", "claude-paper-extraction")
    assert identity.settings == {"effort": "high", "max_output_tokens": 64_000}
    verifier = factory.support_verifier(endpoint, "claude-sonnet-5-5").identity
    assert verifier.verifier_id == "anthropic:claude-sonnet-5-5:claude-support-check"


def test_other_endpoints_get_the_same_prompts_through_the_chat_api() -> None:
    factory = _factory(_Clients())
    endpoint = _endpoint(ProviderId.GROQ)
    identity = factory.extractor(endpoint, "llama-3.3-70b-versatile").identity
    assert (identity.provider, identity.prompt_name) == ("groq", "paper-extraction")
    assert identity.settings == {"max_output_tokens": 16_384, "json_mode": "json_object"}
    reporter = factory.community_reporter(endpoint, "qwen", max_output_tokens=1_000).identity
    assert (reporter.reporter, reporter.prompt_name) == ("groq", "community-report")
    assert reporter.settings["max_output_tokens"] == 1_000


def test_an_extraction_through_groq_is_checked_like_any_other() -> None:
    clients = _Clients([completion(EXTRACTION.model_dump_json())])
    extractor = _factory(clients).extractor(_endpoint(ProviderId.GROQ), "llama-3.3-70b-versatile")
    document = PdfLayoutParser().parse(sample_paper())
    outcome = extractor.extract(document, token_budget=400_000)
    assert outcome.extraction == EXTRACTION
    assert (outcome.input_tokens, outcome.output_tokens) == (1200, 300)
    # Prices are known only for Claude models.
    assert outcome.cost_estimate_usd is None
    assert outcome.notes["request_id"] == "req_openai"
    assert clients.last is not None
    [request] = clients.last.completions.calls
    assert "<paper>" in request["messages"][1]["content"]
    assert "untrusted" in request["messages"][0]["content"].lower()
