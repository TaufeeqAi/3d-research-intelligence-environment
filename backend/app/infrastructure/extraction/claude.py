"""Extraction and the support check with Claude: the model adapters over the Anthropic SDK.

The prompts, the reply schemas and the checks live in ``extraction.model`` and are the same for
every provider; this module keeps the Claude-specific constructors (and the names other modules
and tests import from here).
"""

from typing import Literal

import anthropic

from app.infrastructure.extraction.model import (
    EXTRACTION_PROMPT_NAME,
    EXTRACTION_PROMPT_VERSION,
    EXTRACTION_SYSTEM,
    VERIFIER_PROMPT_NAME,
    VERIFIER_PROMPT_VERSION,
    VERIFIER_SYSTEM,
    ModelExtractor,
    ModelSupportVerifier,
    _Verdict,
    _Verdicts,
    render_paper,
)
from app.infrastructure.llm.anthropic_chat import (
    PRICES,
    AnthropicChat,
    estimate_cost,
    provider_failure,
)

__all__ = [
    "EXTRACTION_PROMPT_NAME",
    "EXTRACTION_PROMPT_VERSION",
    "EXTRACTION_SYSTEM",
    "PRICES",
    "VERIFIER_PROMPT_NAME",
    "VERIFIER_PROMPT_VERSION",
    "VERIFIER_SYSTEM",
    "ClaudeExtractor",
    "ClaudeSupportVerifier",
    "_Verdict",
    "_Verdicts",
    "estimate_cost",
    "provider_failure",
    "render_paper",
]


class ClaudeExtractor(ModelExtractor):
    def __init__(
        self,
        client: anthropic.Anthropic,
        *,
        model: str = "claude-opus-5-5",
        effort: Literal["low", "medium", "high", "xhigh", "max"] = "high",
        max_output_tokens: int = 64_000,
        max_document_characters: int = 600_000,
        use_fallbacks: bool = True,
    ) -> None:
        super().__init__(
            AnthropicChat(client, model, beta=True, use_fallbacks=use_fallbacks),
            effort=effort,
            max_output_tokens=max_output_tokens,
            max_document_characters=max_document_characters,
        )


class ClaudeSupportVerifier(ModelSupportVerifier):
    """Verification layer V3. Items are checked in small batches; each is judged on its own."""

    def __init__(
        self,
        client: anthropic.Anthropic,
        *,
        model: str = "claude-sonnet-5-5",
        effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium",
        batch_size: int = 12,
    ) -> None:
        super().__init__(AnthropicChat(client, model), effort=effort, batch_size=batch_size)
