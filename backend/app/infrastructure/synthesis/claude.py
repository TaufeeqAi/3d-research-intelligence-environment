"""Source-grounded synthesis with Claude: the answer adapter over the Anthropic SDK.

The prompt, the reply schema and the checks live in ``synthesis.model`` and are the same for
every provider; this module keeps the Claude-specific constructor (and the names other modules
and tests import from here).
"""

from typing import Literal

import anthropic

from app.infrastructure.llm.anthropic_chat import AnthropicChat
from app.infrastructure.synthesis.model import (
    SYNTHESIS_PROMPT_NAME,
    SYNTHESIS_PROMPT_VERSION,
    SYNTHESIS_SYSTEM,
    ModelSynthesizer,
    _Answer,
    _Citation,
    _Statement,
    render_passages,
)

__all__ = [
    "SYNTHESIS_PROMPT_NAME",
    "SYNTHESIS_PROMPT_VERSION",
    "SYNTHESIS_SYSTEM",
    "ClaudeSynthesizer",
    "_Answer",
    "_Citation",
    "_Statement",
    "render_passages",
]


class ClaudeSynthesizer(ModelSynthesizer):
    def __init__(
        self,
        client: anthropic.Anthropic,
        *,
        model: str = "claude-opus-5-5",
        effort: Literal["low", "medium", "high", "xhigh", "max"] = "medium",
        max_output_tokens: int = 8_000,
    ) -> None:
        super().__init__(
            AnthropicChat(client, model), effort=effort, max_output_tokens=max_output_tokens
        )
