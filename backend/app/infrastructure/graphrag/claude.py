"""Community reports written by Claude: the reporter adapter over the Anthropic SDK.

The prompt, the reply schema and the checks live in ``graphrag.model`` and are the same for
every provider; this module keeps the Claude-specific constructor (and the names other modules
and tests import from here).
"""

from typing import Literal

import anthropic

from app.infrastructure.graphrag.model import (
    MAX_LINKS,
    MAX_MEMBERS,
    MAX_SPANS_PER_LINK,
    REPORT_PROMPT_NAME,
    REPORT_PROMPT_VERSION,
    REPORT_SYSTEM,
    ModelCommunityReporter,
    _Finding,
    _Report,
    render_community,
)
from app.infrastructure.llm.anthropic_chat import AnthropicChat

__all__ = [
    "MAX_LINKS",
    "MAX_MEMBERS",
    "MAX_SPANS_PER_LINK",
    "REPORT_PROMPT_NAME",
    "REPORT_PROMPT_VERSION",
    "REPORT_SYSTEM",
    "ClaudeCommunityReporter",
    "_Finding",
    "_Report",
    "render_community",
]


class ClaudeCommunityReporter(ModelCommunityReporter):
    def __init__(
        self,
        client: anthropic.Anthropic,
        *,
        model: str = "claude-sonnet-5-5",
        effort: Literal["low", "medium", "high", "xhigh", "max"] = "low",
        max_output_tokens: int = 2_000,
    ) -> None:
        super().__init__(
            AnthropicChat(client, model), effort=effort, max_output_tokens=max_output_tokens
        )
