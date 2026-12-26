"""Builds the task adapters for a model reached through a provider endpoint.

SDK clients hold a connection pool, so one client is kept per endpoint and key version and
shared by every task that uses it. When a key is replaced its version changes, the old client is
dropped and the next request builds a new one; nothing holds a replaced key for longer than the
requests already running with it.
"""

import hashlib
import threading
from collections import OrderedDict
from collections.abc import Callable
from functools import partial
from typing import Any

import anthropic
import openai

from app.application.ports import (
    CommunityReporter,
    CounterEvidenceJudge,
    Extractor,
    ModelEndpoint,
    SupportVerifier,
    Synthesizer,
)
from app.domain.ai.models import PROVIDERS, ApiStyle
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.extraction.model import ModelExtractor, ModelSupportVerifier
from app.infrastructure.graphrag.model import ModelCommunityReporter
from app.infrastructure.llm.anthropic_chat import AnthropicChat
from app.infrastructure.llm.chat import ChatModel
from app.infrastructure.llm.egress import endpoint_client
from app.infrastructure.llm.gateway import NO_KEY
from app.infrastructure.llm.metering import count_retry
from app.infrastructure.llm.openai_chat import OpenAICompatibleChat
from app.infrastructure.synthesis.counterevidence import ModelCounterEvidenceJudge
from app.infrastructure.synthesis.model import ModelSynthesizer

# Output limits per task when the choice names none. The Anthropic values are those the Claude
# adapters have always used; the others suit the smaller output limits of most open models.
ANTHROPIC_OUTPUT_TOKENS = {
    "extraction": 64_000,
    "support_check": 16_000,
    "synthesis": 8_000,
    "counter": 4_000,
    "reports": 2_000,
}
OPENAI_STYLE_OUTPUT_TOKENS = {
    "extraction": 16_384,
    "support_check": 8_192,
    "synthesis": 8_000,
    "counter": 4_000,
    "reports": 2_000,
}
# Long enough for an extraction of a whole paper.
_REQUEST_SECONDS = 600.0

type AnthropicClients = Callable[[str | None], anthropic.Anthropic]
type OpenAIClients = Callable[[str, str | None], openai.OpenAI]


def anthropic_client(api_key: str | None) -> anthropic.Anthropic:
    http = anthropic.DefaultHttpxClient(event_hooks={"request": [count_retry]})
    return anthropic.Anthropic(api_key=api_key, max_retries=3, http_client=http)


def openai_client(
    base_url: str, api_key: str | None, *, allow_private: bool = False
) -> openai.OpenAI:
    """A client that checks where it connects each time, not only when the URL was saved."""
    return openai.OpenAI(
        base_url=base_url,
        api_key=api_key or NO_KEY,
        max_retries=3,
        timeout=_REQUEST_SECONDS,
        http_client=endpoint_client(
            base_url,
            allow_private=allow_private,
            timeout=_REQUEST_SECONDS,
            on_request=count_retry,
        ),
    )


class ProviderAdapterFactory:
    def __init__(
        self,
        *,
        allow_private: bool = False,
        max_clients: int = 64,
        anthropic_clients: AnthropicClients = anthropic_client,
        openai_clients: OpenAIClients | None = None,
    ) -> None:
        self._max_clients = max_clients
        self._anthropic_clients = anthropic_clients
        self._openai_clients = openai_clients or partial(openai_client, allow_private=allow_private)
        self._clients: OrderedDict[tuple[object, ...], Any] = OrderedDict()
        self._lock = threading.Lock()

    # ------------------------------------------------------------------- adapters
    def extractor(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> Extractor:
        chat = self.chat(endpoint, model, fallbacks=True)
        return ModelExtractor(
            chat, max_output_tokens=max_output_tokens or self._limit(endpoint, "extraction")
        )

    def support_verifier(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> SupportVerifier:
        return ModelSupportVerifier(
            self.chat(endpoint, model),
            max_output_tokens=max_output_tokens or self._limit(endpoint, "support_check"),
        )

    def synthesizer(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> Synthesizer:
        return ModelSynthesizer(
            self.chat(endpoint, model),
            max_output_tokens=max_output_tokens or self._limit(endpoint, "synthesis"),
        )

    def counter_judge(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> CounterEvidenceJudge:
        return ModelCounterEvidenceJudge(
            self.chat(endpoint, model),
            max_output_tokens=max_output_tokens or self._limit(endpoint, "counter"),
        )

    def community_reporter(
        self, endpoint: ModelEndpoint, model: str, *, max_output_tokens: int | None = None
    ) -> CommunityReporter:
        return ModelCommunityReporter(
            self.chat(endpoint, model),
            max_output_tokens=max_output_tokens or self._limit(endpoint, "reports"),
        )

    # ----------------------------------------------------------------------- chat
    def chat(self, endpoint: ModelEndpoint, model: str, *, fallbacks: bool = False) -> ChatModel:
        """A chat model over the endpoint's shared client. ``fallbacks`` lets Anthropic serve
        an overloaded model with another one (extraction only); other providers ignore it."""
        spec = PROVIDERS[endpoint.provider]
        client = self._client(endpoint)
        if spec.style is ApiStyle.ANTHROPIC:
            return AnthropicChat(client, model, beta=fallbacks, use_fallbacks=fallbacks)
        return OpenAICompatibleChat(client, endpoint.provider, model)

    @staticmethod
    def _limit(endpoint: ModelEndpoint, task: str) -> int:
        if PROVIDERS[endpoint.provider].style is ApiStyle.ANTHROPIC:
            return ANTHROPIC_OUTPUT_TOKENS[task]
        return OPENAI_STYLE_OUTPUT_TOKENS[task]

    def _client(self, endpoint: ModelEndpoint) -> Any:
        spec = PROVIDERS[endpoint.provider]
        base_url = endpoint.base_url or spec.base_url
        # The deployment's own key has no credential id; a digest tells two such keys apart
        # without keeping the key in the cache key.
        owner: object = (
            endpoint.credential_id or hashlib.sha256((endpoint.api_key or "").encode()).hexdigest()
        )
        key = (endpoint.provider, base_url, owner, endpoint.version)
        with self._lock:
            client = self._clients.get(key)
            if client is not None:
                self._clients.move_to_end(key)
                return client
            # A newer version of the same credential replaces the older clients.
            for stale in [k for k in self._clients if k[2] == owner and k[3] != endpoint.version]:
                del self._clients[stale]
            if spec.style is ApiStyle.ANTHROPIC:
                client = self._anthropic_clients(endpoint.api_key)
            else:
                if not base_url:
                    raise IngestionFailure(
                        FailureClass.PROVIDER_ERROR, f"{spec.name} has no base URL"
                    )
                client = self._openai_clients(base_url, endpoint.api_key)
            self._clients[key] = client
            while len(self._clients) > self._max_clients:
                self._clients.popitem(last=False)
            return client
