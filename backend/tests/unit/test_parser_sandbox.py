"""The parser process under attack from inside, and what the worker does with what it returns.

Each attack runs in the real process with the real restrictions (tests/support/sandbox_attacks).
The attacks named ``native`` run without Python's audit hook and show what the kernel refuses by
itself; they need Linux, where production runs.
"""

import gzip
import json
import socket
import sys
import tempfile
import time
from collections.abc import Iterator
from pathlib import Path
from typing import Any

import pytest

from app.core.config import Settings
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.parsing import confinement, sandbox
from app.infrastructure.parsing.pdf import PdfLayoutParser
from app.infrastructure.parsing.sandbox import (
    ParserIsolationError,
    SandboxedPdfParser,
    remove_leftovers,
    remove_tree,
)
from tests.support.pdf import sample_paper

ATTACKS = "tests.support.sandbox_attacks"
MEBIBYTE = 1024 * 1024
needs_linux = pytest.mark.skipif(sys.platform != "linux", reason="needs the Linux kernel")

FILE_ATTACKS = ["read", "read_low_level", "read_relative", "overwrite", "delete"]
CALL_ATTACKS = ["start_program", "run_shell", "start_thread", "signal_parent"]
NETWORK_ATTACKS = ["connect", "send_datagram", "look_up_name", "listen"]
POSIX_ATTACKS = ["fork"] if sys.platform != "win32" else []


@pytest.fixture(autouse=True)
def workspaces(tmp_path_factory: pytest.TempPathFactory, monkeypatch: pytest.MonkeyPatch) -> Path:
    """The directory in which the sandbox works; it must be empty again after every test."""
    directory = tmp_path_factory.mktemp("workspaces")
    monkeypatch.setattr(tempfile, "tempdir", str(directory))
    return directory


@pytest.fixture
def secret(tmp_path: Path) -> Path:
    file = tmp_path / "secret.env"
    file.write_text("PROVIDER_KEY=not-a-real-key")
    return file


@pytest.fixture
def listener() -> Iterator[int]:
    with socket.create_server(("127.0.0.1", 0)) as server:
        yield server.getsockname()[1]


def attack(name: str, *, entry_point: str = ATTACKS, **target: Any) -> dict[str, object]:
    parser = SandboxedPdfParser(
        timeout_seconds=30, memory_bytes=512 * MEBIBYTE, max_output_bytes=MEBIBYTE,
        entry_point=entry_point,
    )  # fmt: skip
    result, output = parser.run(name, json.dumps(target).encode())
    remove_tree(output.parent)
    return result


def assert_blocked(result: dict[str, object]) -> None:
    assert result["status"] == "blocked", result


# ------------------------------------------------------------------------- from inside
@pytest.mark.parametrize("name", [*NETWORK_ATTACKS, *CALL_ATTACKS, *POSIX_ATTACKS])
def test_parsing_code_cannot_reach_the_network_or_start_anything(name: str, listener: int) -> None:
    assert_blocked(attack(name, port=listener))


@pytest.mark.parametrize("name", FILE_ATTACKS)
def test_parsing_code_cannot_touch_files_outside_its_output(name: str, secret: Path) -> None:
    assert_blocked(attack(name, path=str(secret)))
    assert secret.read_text() == "PROVIDER_KEY=not-a-real-key"


@pytest.mark.parametrize("path", ["backend/app/core/config.py", "backend", ".env.example"])
def test_parsing_code_cannot_read_the_application_or_its_settings(path: str) -> None:
    target = Path(sandbox.__file__).resolve().parents[4] / path
    assert_blocked(attack("list" if target.is_dir() else "read", path=str(target)))


def test_parsing_code_cannot_read_the_paper_of_another_job(workspaces: Path) -> None:
    other = workspaces / "research-parse-other"
    other.mkdir()
    paper = other / "input.pdf"
    paper.write_bytes(b"%PDF-1.7 confidential")
    assert_blocked(attack("read", path=str(paper)))
    assert_blocked(attack("list", path=str(workspaces)))
    assert_blocked(attack("create", path=str(other / "planted")))


def test_parsing_code_finds_no_environment() -> None:
    assert_blocked(attack("environment"))


@pytest.mark.parametrize("name", ["empty_the_hook_list", "replace_what_the_hook_uses"])
def test_python_code_cannot_switch_the_audit_hook_off(name: str, secret: Path) -> None:
    assert_blocked(attack(name, path=str(secret)))


def test_parsing_code_cannot_load_native_libraries() -> None:
    assert_blocked(attack("load_native_code"))


# ----------------------------------------------------------- the kernel's layer, by itself
@needs_linux
def test_this_machine_isolates_the_parser_as_production_requires() -> None:
    layers = SandboxedPdfParser(require_kernel_isolation=True).isolation()
    assert layers >= confinement.KERNEL_LAYERS


@needs_linux
@pytest.mark.parametrize("name", [*NETWORK_ATTACKS, "start_program", "fork", "start_thread",
                                  "signal_parent", "system_calls"])  # fmt: skip
def test_the_kernel_refuses_native_code_the_network_and_processes(name: str, listener: int) -> None:
    assert_blocked(attack(f"native_{name}", port=listener))


@needs_linux
@pytest.mark.parametrize("name", [*FILE_ATTACKS, "link", "replace_what_the_hook_uses"])
def test_the_kernel_refuses_native_code_the_files_of_others(name: str, secret: Path) -> None:
    assert_blocked(attack(f"native_{name}", path=str(secret)))
    assert secret.read_text() == "PROVIDER_KEY=not-a-real-key"


@needs_linux
def test_the_kernel_refuses_the_environment_of_the_worker() -> None:
    # Same user, so without the isolation the worker's provider keys would be readable here.
    assert_blocked(attack("native_read", path=f"/proc/{_pid()}/environ"))


def _pid() -> int:
    import os

    return os.getpid()


# ------------------------------------------------------------------------- exhaustion
def test_a_parser_that_takes_too_much_memory_fails_alone() -> None:
    result = attack("hog_memory")
    assert (result["status"], result["message"]) == ("parser_error", "the parser ran out of memory")


def test_a_parser_that_never_ends_is_stopped(workspaces: Path) -> None:
    parser = SandboxedPdfParser(timeout_seconds=2, entry_point=ATTACKS)
    started = time.monotonic()
    with pytest.raises(IngestionFailure, match="longer than 2 seconds") as raised:
        parser.run("hog_time", b"")
    assert raised.value.failure_class is FailureClass.TIMEOUT
    assert time.monotonic() - started < 15
    assert list(workspaces.iterdir()) == []


def test_a_parser_that_floods_its_console_does_no_harm() -> None:
    assert_blocked(attack("flood_the_console"))


def test_a_parser_that_writes_more_than_it_may_is_a_failed_job(workspaces: Path) -> None:
    assert_failed("hog_disk", b"", "missing or too large|No space|File too large")
    assert list(workspaces.iterdir()) == []


# ------------------------------------------------------------- what the worker believes
def assert_failed(name: str, data: bytes, message: str) -> None:
    parser = SandboxedPdfParser(timeout_seconds=30, max_output_bytes=MEBIBYTE, entry_point=ATTACKS)
    with pytest.raises(IngestionFailure, match=message) as raised:
        parser.parse(name.encode() + b"\n" + data)
    assert raised.value.failure_class is FailureClass.PARSER_ERROR


@pytest.mark.parametrize(
    ("name", "message"),
    [
        ("crash", "without a result"),
        ("claim_nothing", "missing"),
        ("claim_result_that_is_not_json", "unreadable result"),
        ("claim_result_that_is_huge", "without a result"),
        ("claim_result_that_is_a_list", "unreadable result"),
    ],
)
def test_a_parser_without_a_proper_result_is_a_failed_job(
    name: str, message: str, workspaces: Path
) -> None:
    assert_failed(name, b"", message)
    assert list(workspaces.iterdir()) == []


def test_the_worker_does_not_follow_a_link_the_parser_left(secret: Path) -> None:
    parser = SandboxedPdfParser(entry_point="tests.support.sandbox_attacks_unconfined")
    with pytest.raises(IngestionFailure, match="missing"):
        parser.parse(b"link_as_result\n" + json.dumps({"path": str(secret)}).encode())
    assert secret.exists()


@pytest.fixture(scope="module")
def honest() -> dict[str, Any]:
    return PdfLayoutParser().parse(sample_paper()).to_json()


def packed(document: object) -> bytes:
    return gzip.compress(json.dumps(document).encode())


def test_an_honest_document_passes_the_checks(honest: dict[str, Any]) -> None:
    parser = SandboxedPdfParser(entry_point=ATTACKS)
    assert parser.parse(b"return\n" + packed(honest)).to_json() == honest


@pytest.mark.parametrize(
    ("change", "message"),
    [
        ({"text": "short"}, "do not cover its text"),
        ({"text": "\x00"}, "cannot be stored"),
        ({"text": 5}, "wrong shape|not text"),
        ({"text": None}, "wrong shape|not text"),
        ({"pages": []}, "no pages"),
        ({"pages": "12"}, "wrong shape"),
        ({"lines": [[1, 5, 2, 0, 0, []]]}, "wrong shape|out of place"),
        ({"format": "something else"}, "format"),
        ({"text_over_images": [[5, 1]]}, "out of place"),
        ({"hidden_text": [[1, "no such reason", 3]]}, "wrong shape"),
    ],
)
def test_a_forged_document_is_refused(
    honest: dict[str, Any], change: dict[str, Any], message: str
) -> None:
    assert_failed("return", packed({**honest, **change}), message)


@pytest.mark.parametrize(
    "blob",
    [b"", b"not gzip", gzip.compress(b"not json"), packed([]), packed("text"),
     gzip.compress(b"[" * 500_000), packed({"text": "cut short"})[:-9]],
    ids=["empty", "no-gzip", "no-json", "list", "string", "nested", "cut-short"],
)  # fmt: skip
def test_output_that_is_not_a_document_is_refused(blob: bytes) -> None:
    assert_failed("return", blob, "unreadable|wrong shape|cut short|format|not a")


def test_a_small_output_that_unpacks_to_a_huge_one_is_refused() -> None:
    bomb = gzip.compress(b" " * (64 * MEBIBYTE))
    assert len(bomb) < 100_000
    assert_failed("return", bomb, "too large")


# -------------------------------------------------------------------- required isolation
def test_a_machine_without_the_required_isolation_parses_nothing(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The entry point here is told that the kernel offers nothing."""
    parser = SandboxedPdfParser(
        require_kernel_isolation=True, entry_point="tests.support.sandbox_without_kernel"
    )
    with pytest.raises(ParserIsolationError, match="kernel_file_access, kernel_system_calls"):
        parser.isolation()
    with pytest.raises(IngestionFailure, match="could not be isolated") as raised:
        parser.parse(sample_paper())
    assert raised.value.failure_class is FailureClass.INTERNAL_ERROR


def test_a_worker_does_not_start_where_the_parser_cannot_be_isolated(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app import worker

    def on_a_machine_without(settings: Settings) -> SandboxedPdfParser:
        return SandboxedPdfParser(
            require_kernel_isolation=settings.parser_isolation_required,
            entry_point="tests.support.sandbox_without_kernel",
        )

    monkeypatch.setattr(worker, "document_parser", on_a_machine_without)
    settings = Settings(_env_file=None, environment="test")
    assert worker.prepare_parser(settings) is True
    required = settings.model_copy(update={"require_parser_isolation": True})
    assert worker.prepare_parser(required) is False


def test_the_layers_of_isolation_are_reported() -> None:
    layers = SandboxedPdfParser().isolation()
    assert layers >= {confinement.RESOURCE_LIMITS, confinement.AUDIT_HOOK}


# ------------------------------------------------------------------------- leftovers
def test_workspaces_of_killed_workers_are_removed_after_a_while(workspaces: Path) -> None:
    for name in ("research-parse-old", "unrelated"):
        (workspaces / name / "output").mkdir(parents=True)
    paper = workspaces / "research-parse-old" / "input.pdf"
    paper.write_bytes(b"%PDF-1.7")
    paper.chmod(0o400)
    assert remove_leftovers() == 0  # it may belong to a parser that is running
    assert remove_leftovers(now=time.time() + 7 * 60 * 60) == 1
    assert [path.name for path in workspaces.iterdir()] == ["unrelated"]
