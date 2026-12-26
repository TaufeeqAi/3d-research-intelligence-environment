"""JSON that is well formed and still of no use to anybody (SEC-RQ-3).

The schemas limit the length of every text and list they know. This covers what they do not see:
how deep and how large a free object is, and text that PostgreSQL and UTF-8 cannot hold, which
would otherwise end as an error of the server.
"""

import json
import math
from typing import Annotated, Any

from pydantic import AfterValidator

# The deepest body the schemas describe has six levels.
MAX_DEPTH = 16
# A table of evidence with 500 cells and 200 boxes has about 2,500 values.
MAX_VALUES = 20_000
# A free object, written as JSON.
MAX_OBJECT_CHARACTERS = 20_000


def unstorable(text: str) -> bool:
    """A NUL character, which PostgreSQL refuses, or half of a surrogate pair, which is not
    text. JSON can write both."""
    if "\x00" in text:
        return True
    if text.isascii():
        return False
    try:
        text.encode()
    except UnicodeEncodeError:
        return True
    return False


def _refuse_unstorable(text: str | None) -> str | None:
    if text is not None and unstorable(text):
        raise ValueError("contains a character that cannot be stored")
    return text


# The furthest a list can be read. PostgreSQL has to pass over every row before it.
MAX_OFFSET = 1_000_000

# For text that arrives outside JSON: form fields and query parameters.
Storable = AfterValidator(_refuse_unstorable)


def unusable_json(value: Any) -> str | None:
    """Why the parsed JSON is refused, or None."""
    level = [value]
    values = 0
    for _ in range(MAX_DEPTH):
        following: list[Any] = []
        for item in level:
            if isinstance(item, dict):
                following += item
                following += item.values()
            elif isinstance(item, list):
                following += item
            elif isinstance(item, str):
                if unstorable(item):
                    return "the request contains a character that cannot be stored"
            elif isinstance(item, float) and not math.isfinite(item):
                return "the request contains a number that is not finite"
        values += len(following)
        if values > MAX_VALUES:
            return f"the request contains more than {MAX_VALUES} values"
        if not following:
            return None
        level = following
    return f"the request is nested deeper than {MAX_DEPTH} levels"


def _small_object(value: dict[str, Any]) -> dict[str, Any]:
    if len(json.dumps(value)) > MAX_OBJECT_CHARACTERS:
        raise ValueError(f"is larger than {MAX_OBJECT_CHARACTERS} characters")
    return value


# A free object of notes: a feasibility estimate, a compute estimate. How deep it may be is
# checked for the whole body, before this.
type SmallObject = Annotated[dict[str, Any], AfterValidator(_small_object)]
