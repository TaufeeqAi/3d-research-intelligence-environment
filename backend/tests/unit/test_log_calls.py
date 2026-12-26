"""Every log call of the application passes the redaction as it is written.

The redaction drops a field it does not know, which would lose a fact somebody meant to log.
This test finds such a call when it is written instead of during an incident. It also keeps
messages constant: a message that is put together can carry anything.
"""

import ast
import re
from collections.abc import Iterator
from pathlib import Path

import app
from app.core.redaction import LOG_FIELDS

APP_DIR = Path(app.__file__).parent
LEVELS = {"debug", "info", "warning", "error", "exception", "critical"}
_FIELD = re.compile(r"(\w+)=%[sdrf]")


def _log_calls() -> Iterator[tuple[str, ast.Call]]:
    for path in sorted(APP_DIR.rglob("*.py")):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr in LEVELS
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "logger"
            ):
                yield f"{path.relative_to(APP_DIR).as_posix()}:{node.lineno}", node


def test_log_messages_are_constants_with_named_values() -> None:
    wrong = []
    for place, call in _log_calls():
        message = call.args[0] if call.args else None
        text = message.value if isinstance(message, ast.Constant) else None
        if not isinstance(text, str) or len(_FIELD.findall(text)) != len(call.args) - 1:
            wrong.append(place)
    assert wrong == []


def test_log_fields_are_reviewed() -> None:
    unknown = {}
    seen = 0
    for place, call in _log_calls():
        seen += 1
        names = {keyword.arg for keyword in call.keywords if keyword.arg is not None}
        if call.args and isinstance(call.args[0], ast.Constant):
            names |= set(_FIELD.findall(str(call.args[0].value)))
        extra = names - LOG_FIELDS - {"exc_info"}
        if extra:
            unknown[place] = sorted(extra)
    assert unknown == {}
    assert seen > 15  # the scan still finds the calls
