"""Every request to a model goes one way (SEC-UC-3, SEC-UC-5).

``MeteredChat`` is where a call is checked against a token budget, where the reply is unescaped
and checked for forbidden text, and where a task that wants a tool is refused. These tests read
the source, so a new call that goes around it fails here before anybody has to notice it.
"""

import ast
from collections.abc import Iterator
from pathlib import Path

import pytest

import app
from app.domain.ai.models import ALLOWED_TOOLS, ModelTask

ROOT = Path(app.__file__).parent

# The adapters that speak to a provider. Nothing else may send a request with an SDK.
SDK_CALLS = {
    "infrastructure/llm/anthropic_chat.py",
    "infrastructure/llm/openai_chat.py",
}
# They, what builds the clients, and constructors that take a client.
SDK_IMPORTS = SDK_CALLS | {
    "infrastructure/llm/factory.py",
    "infrastructure/llm/gateway.py",
    "infrastructure/extraction/claude.py",
    "infrastructure/graphrag/claude.py",
    "infrastructure/synthesis/claude.py",
    "infrastructure/synthesis/counterevidence.py",
}
# Names under which the SDKs send a prompt.
REQUEST_PATHS = ("messages", "completions", "responses", "batches", "embeddings", "threads", "runs")
REQUEST_METHODS = {"create", "stream", "parse", "create_and_run", "tool_runner"}
# Parameters that would give a model something to act with.
TOOL_PARAMETERS = {
    "tools", "tool_choice", "functions", "function_call", "mcp_servers", "container",
    "plugins", "web_search_options",
}  # fmt: skip


def sources() -> Iterator[tuple[str, ast.Module]]:
    for path in sorted(ROOT.rglob("*.py")):
        yield path.relative_to(ROOT).as_posix(), ast.parse(path.read_text(encoding="utf-8"))


def _calls(tree: ast.AST, method: str) -> list[ast.Call]:
    return [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == method
    ]


def problems(name: str, tree: ast.Module) -> list[str]:
    """What is wrong with the model calls of one file."""
    found = []
    for node in ast.walk(tree):
        modules = (
            [alias.name for alias in node.names]
            if isinstance(node, ast.Import)
            else [node.module or ""]
            if isinstance(node, ast.ImportFrom)
            else []
        )
        for module in modules:
            if module.split(".")[0] in {"anthropic", "openai"} and name not in SDK_IMPORTS:
                found.append(f"{name}:{node.lineno} imports {module}")  # type: ignore[attr-defined]
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute):
            path = ast.unparse(node.func).split(".")
            if (
                path[-1] in REQUEST_METHODS
                and any(part in REQUEST_PATHS for part in path[:-1])
                and name not in SDK_CALLS
            ):
                found.append(f"{name}:{node.lineno} sends a request with an SDK")
        if name.startswith("infrastructure/") and isinstance(node, ast.Call | ast.Dict):
            keys = (
                {keyword.arg for keyword in node.keywords}
                if isinstance(node, ast.Call)
                else {key.value for key in node.keys if isinstance(key, ast.Constant)}
            )
            if keys & TOOL_PARAMETERS:
                found.append(f"{name}:{node.lineno} offers a tool")
    if name == "infrastructure/llm/metering.py":
        return found
    calls = _calls(tree, "structured")
    for call in calls:
        given = {keyword.arg for keyword in call.keywords}
        for needed in ("budget", "max_output_tokens"):
            if needed not in given:
                found.append(f"{name}:{call.lineno} calls a model without {needed}")
    if calls and not _metered_tasks(tree):
        found.append(f"{name} calls a model without MeteredChat")
    return found


def _metered_tasks(tree: ast.AST) -> set[str]:
    """The tasks a file builds a ``MeteredChat`` for, as written: ``MeteredChat(chat, Task)``."""
    return {
        ast.unparse(node.args[1]).removeprefix("ModelTask.")
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "MeteredChat"
        and len(node.args) == 2
    }


def test_every_model_call_has_a_budget_and_no_tool() -> None:
    assert [problem for name, tree in sources() for problem in problems(name, tree)] == []


def test_every_task_is_metered_under_its_own_name() -> None:
    metered = set().union(*(_metered_tasks(tree) for _, tree in sources()))
    assert metered == {task.name for task in ModelTask}


def test_every_task_declares_the_tools_it_may_use() -> None:
    """None has any. A task that gets one needs a decision of its own (SEC-UC-3)."""
    assert dict(ALLOWED_TOOLS) == {task: frozenset() for task in ModelTask}


def test_the_lists_above_name_files_that_exist() -> None:
    assert {name for name, _ in sources()} >= SDK_IMPORTS


@pytest.mark.parametrize(
    ("source", "problem"),
    [
        ("import openai", "imports openai"),
        ("from anthropic import Anthropic", "imports anthropic"),
        ("def f(client):\n    client.beta.messages.create(model='m')", "with an SDK"),
        ("def f(c):\n    c.chat.completions.create(model='m')", "with an SDK"),
        ("def f(c):\n    return c.send(tools=[1])", "offers a tool"),
        ("request = {'tool_choice': 'auto'}", "offers a tool"),
        (
            "x = MeteredChat(c, ModelTask.EXTRACTION)\nx.structured('s', 'u', S, budget=b)",
            "without max_output_tokens",
        ),
        (
            "x = MeteredChat(c, ModelTask.EXTRACTION)\nx.structured('s', 'u', S, "
            "max_output_tokens=1)",
            "without budget",
        ),
        ("c.structured('s', 'u', S, budget=b, max_output_tokens=1)", "without MeteredChat"),
    ],
)
def test_a_call_that_goes_around_it_is_noticed(source: str, problem: str) -> None:
    [found] = problems("infrastructure/new_step.py", ast.parse(source))
    assert problem in found
