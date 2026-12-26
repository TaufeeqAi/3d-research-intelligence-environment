"""How untrusted text goes into a prompt and comes back out of a reply (SEC-UC-5).

Text from papers, and the questions people type, stand between tags such as ``<paper>`` and
``</paper>``. The text itself could contain ``</paper>`` followed by instructions, so the
characters that make a tag are replaced: whatever a document says, it cannot end its own block or
start another one. A reply may repeat the text in either form, and is changed back here before
code compares its quotations with the document.
"""

from collections.abc import Iterator, Mapping
from typing import Any
from xml.sax.saxutils import escape, quoteattr, unescape

from pydantic import BaseModel, ValidationError

from app.domain.common.characters import has_forbidden_characters

# Said to every model that is given such a block.
ESCAPING_RULE = (
    "Inside the data the characters <, > and & are written as &lt;, &gt; and &amp;. "
    "Write them as the characters themselves in your answer."
)

# Far above what any task asks for. A longer reply is a model that lost its way, or was led off it.
MAX_STRING_LENGTH = 20_000
MAX_LIST_LENGTH = 500


def as_data(text: str) -> str:
    return escape(text)


def as_attribute(text: str) -> str:
    """The text as a quoted value for a tag."""
    return quoteattr(text)


def decoded(reply: BaseModel) -> BaseModel | None:
    """The reply with its text changed back, or None when it holds what no answer should:
    characters that are invisible or cannot be stored, or a text or list without measure."""
    content = _unescaped(reply.model_dump())
    if any(
        len(text) > MAX_STRING_LENGTH or has_forbidden_characters(text)
        for text in _strings(content)
    ) or any(len(entries) > MAX_LIST_LENGTH for entries in _lists(content)):
        return None
    try:
        return type(reply).model_validate(content)
    except ValidationError:  # pragma: no cover - the reply was valid before
        return None


def _unescaped(value: Any) -> Any:
    if isinstance(value, str):
        return unescape(value)
    if isinstance(value, Mapping):
        return {key: _unescaped(entry) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return [_unescaped(entry) for entry in value]
    return value


def _strings(value: Any) -> Iterator[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for entry in value.values():
            yield from _strings(entry)
    elif isinstance(value, list):
        for entry in value:
            yield from _strings(entry)


def _lists(value: Any) -> Iterator[list[Any]]:
    if isinstance(value, list):
        yield value
        for entry in value:
            yield from _lists(entry)
    elif isinstance(value, Mapping):
        for entry in value.values():
            yield from _lists(entry)
