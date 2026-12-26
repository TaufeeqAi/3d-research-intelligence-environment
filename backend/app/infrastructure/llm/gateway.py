"""Checks provider endpoints and keys, and lists the models a key can use.

Used by the settings when a key is added, replaced or tested, and when a person picks a model.

A base URL a person types is an address this server will call, so on a hosted deployment it
must be https and must not resolve to a private, loopback or link-local address: otherwise the
settings page could be used to reach machines inside the network (server-side request forgery).
Local and test deployments may allow private addresses, so a model served by Ollama on the same
machine can be used. The check here gives the person a clear answer when the URL is saved; a
name can resolve elsewhere later, so the same rule is applied again to every connection
(``egress``).
"""

import threading
import time
from collections.abc import Callable
from typing import Any
from urllib.parse import urlsplit

import anthropic
import openai

from app.application.ports import ModelEndpoint, ModelInfo
from app.domain.ai.models import PROVIDERS, ApiStyle, ProviderCheckFailed, ProviderId, ProviderSpec
from app.domain.common.errors import InvalidInputError
from app.infrastructure.llm.egress import (
    EndpointRefused,
    Resolver,
    endpoint_client,
    is_public,
    resolve,
)

type AnthropicClients = Callable[[str | None, float], anthropic.Anthropic]
type OpenAIClients = Callable[[str, str | None, float], openai.OpenAI]

_CACHE_SECONDS = 600.0
# Placeholder for endpoints that take no key; the SDK insists on a value.
NO_KEY = "not-needed"


def _anthropic_client(api_key: str | None, timeout: float) -> anthropic.Anthropic:
    return anthropic.Anthropic(api_key=api_key, max_retries=1, timeout=timeout)


def _number(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _is_zero(value: Any) -> bool:
    try:
        return float(value) == 0.0
    except TypeError, ValueError:
        return False


class HttpProviderGateway:
    def __init__(
        self,
        *,
        allow_private: bool,
        timeout_seconds: float = 20.0,
        anthropic_clients: AnthropicClients = _anthropic_client,
        openai_clients: OpenAIClients | None = None,
        resolver: Resolver = resolve,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._allow_private = allow_private
        self._timeout = timeout_seconds
        self._anthropic_clients = anthropic_clients
        self._openai_clients = openai_clients or self._openai_client
        self._resolver = resolver
        self._clock = clock
        self._cache: dict[tuple[object, ...], tuple[float, tuple[ModelInfo, ...]]] = {}
        self._lock = threading.Lock()

    def _openai_client(self, base_url: str, api_key: str | None, timeout: float) -> openai.OpenAI:
        return openai.OpenAI(
            base_url=base_url,
            api_key=api_key or NO_KEY,
            max_retries=1,
            timeout=timeout,
            http_client=endpoint_client(
                base_url,
                allow_private=self._allow_private,
                timeout=timeout,
                resolver=self._resolver,
            ),
        )

    # ------------------------------------------------------------------ endpoints
    def check_base_url(self, provider: ProviderId, base_url: str | None) -> str | None:
        spec = PROVIDERS[provider]
        if not spec.base_url_editable:
            return spec.base_url
        text = (base_url or "").strip().rstrip("/") or (spec.base_url or "")
        if not text:
            raise InvalidInputError(f"{spec.name} needs a base URL")
        parts = urlsplit(text)
        if parts.scheme not in ("http", "https") or not parts.hostname:
            raise InvalidInputError("the base URL must be an http or https address with a host")
        if parts.username or parts.password:
            raise InvalidInputError("the base URL must not contain a user name or password")
        if parts.query or parts.fragment:
            raise InvalidInputError("the base URL must not have a query or a fragment")
        try:
            port = parts.port
        except ValueError as error:
            raise InvalidInputError("the base URL has an invalid port") from error
        if self._allow_private:
            return text
        if parts.scheme != "https":
            raise InvalidInputError("this server calls model endpoints over https only")
        host = parts.hostname
        try:
            addresses = list(self._resolver(host, port or 443))
        except (OSError, UnicodeError) as error:
            raise InvalidInputError(f"the host {host} could not be found") from error
        if not addresses:
            raise InvalidInputError(f"the host {host} could not be found")
        if not all(is_public(address) for address in addresses):
            raise InvalidInputError(
                f"{host} is a private or local address, which this server may not call"
            )
        return text

    # --------------------------------------------------------------------- models
    def list_models(self, endpoint: ModelEndpoint) -> list[ModelInfo]:
        key = (endpoint.credential_id, endpoint.version, endpoint.base_url)
        now = self._clock()
        if endpoint.credential_id is not None:
            with self._lock:
                cached = self._cache.get(key)
            if cached is not None and cached[0] > now:
                return list(cached[1])
        spec = PROVIDERS[endpoint.provider]
        if spec.style is ApiStyle.ANTHROPIC:
            models = self._anthropic_models(endpoint, spec)
        else:
            models = self._openai_models(endpoint, spec)
        unique = {model.id: model for model in models}
        result = tuple(sorted(unique.values(), key=lambda model: model.id))
        if endpoint.credential_id is not None:
            with self._lock:
                self._cache[key] = (now + _CACHE_SECONDS, result)
        return list(result)

    def _anthropic_models(self, endpoint: ModelEndpoint, spec: ProviderSpec) -> list[ModelInfo]:
        client = self._anthropic_clients(endpoint.api_key, self._timeout)
        try:
            return [
                ModelInfo(id=item.id, name=getattr(item, "display_name", None))
                for item in client.models.list()
            ]
        except anthropic.AnthropicError as error:
            raise _anthropic_check_failure(error, spec) from error

    def _openai_models(self, endpoint: ModelEndpoint, spec: ProviderSpec) -> list[ModelInfo]:
        base_url = endpoint.base_url or spec.base_url
        if not base_url:
            raise InvalidInputError(f"{spec.name} needs a base URL")
        client = self._openai_clients(base_url, endpoint.api_key, self._timeout)
        try:
            if endpoint.provider is ProviderId.OPENROUTER:
                self._check_openrouter_key(client)
            return [_openai_model(item, endpoint.provider) for item in client.models.list()]
        except openai.OpenAIError as error:
            raise _openai_check_failure(error, spec, base_url) from error

    @staticmethod
    def _check_openrouter_key(client: openai.OpenAI) -> None:
        """OpenRouter lists its models without a key, so the key is checked on its own."""
        try:
            client.get("/key", cast_to=object)
        except openai.NotFoundError:
            # An older deployment without the endpoint: the key is checked on first use.
            return


def _openai_model(item: Any, provider: ProviderId) -> ModelInfo:
    extra: dict[str, Any] = dict(getattr(item, "model_extra", None) or {})
    model_id = str(item.id)
    if provider is ProviderId.GEMINI:
        model_id = model_id.removeprefix("models/")
    pricing = extra.get("pricing")
    free_price = (
        isinstance(pricing, dict)
        and _is_zero(pricing.get("prompt"))
        and _is_zero(pricing.get("completion"))
    )
    name = extra.get("name") or extra.get("display_name")
    return ModelInfo(
        id=model_id,
        name=str(name) if name else None,
        free=provider is ProviderId.OLLAMA or model_id.endswith(":free") or free_price,
        context_window=_number(extra.get("context_length")) or _number(extra.get("context_window")),
    )


def _anthropic_check_failure(
    error: anthropic.AnthropicError, spec: ProviderSpec
) -> ProviderCheckFailed:
    if isinstance(error, anthropic.APIStatusError):
        if error.status_code in (401, 403):
            return ProviderCheckFailed(f"{spec.name} rejected the key", rejected=True)
        return ProviderCheckFailed(
            f"{spec.name} answered with status {error.status_code}", rejected=False
        )
    return ProviderCheckFailed(f"{spec.name} could not be reached", rejected=False)


def _openai_check_failure(
    error: openai.OpenAIError, spec: ProviderSpec, base_url: str
) -> ProviderCheckFailed:
    if isinstance(error, openai.APIStatusError):
        if error.status_code in (401, 403):
            return ProviderCheckFailed(f"{spec.name} rejected the key", rejected=True)
        return ProviderCheckFailed(
            f"{spec.name} answered with status {error.status_code}", rejected=False
        )
    if isinstance(error.__cause__, EndpointRefused):
        return ProviderCheckFailed(
            f"{base_url} leads to a private or local address, which this server may not call",
            rejected=False,
        )
    return ProviderCheckFailed(f"{spec.name} could not be reached at {base_url}", rejected=False)
