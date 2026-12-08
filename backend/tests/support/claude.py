"""A stand-in for the Anthropic client: scripted replies, and a record of what was sent."""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from types import SimpleNamespace
from typing import Any


@dataclass
class FakeStream:
    message: Any
    request_id: str = "req_test"

    def get_final_message(self) -> Any:
        return self.message


@dataclass
class FakeMessages:
    replies: list[Any]
    calls: list[dict[str, Any]] = field(default_factory=list)

    @contextmanager
    def stream(self, **request: Any) -> Iterator[FakeStream]:
        self.calls.append(request)
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        yield FakeStream(reply)


def fake_client(replies: list[Any]) -> Any:
    """A client whose ``messages.stream`` returns ``replies`` in order; an exception is raised."""
    messages = FakeMessages(replies)
    return SimpleNamespace(messages=messages, beta=SimpleNamespace(messages=messages))


def fake_message(parsed: Any, *, stop_reason: str = "end_turn", output_tokens: int = 500) -> Any:
    usage = SimpleNamespace(
        input_tokens=1000,
        output_tokens=output_tokens,
        cache_read_input_tokens=0,
        cache_creation_input_tokens=0,
    )
    return SimpleNamespace(
        parsed_output=parsed, stop_reason=stop_reason, usage=usage, model="claude-opus-5-5"
    )
