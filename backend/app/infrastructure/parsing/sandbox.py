"""Runs the PDF parser in a separate, restricted process (ADR-020).

The child process gets the input as a read-only file and one writable output directory, a minimal
environment (no database URLs, no provider keys), a wall-clock timeout enforced here, and the
restrictions it applies to itself in :mod:`confinement`. A crash, a hang or a resource bomb in the
parser therefore costs one failed job, not the worker.

What comes back is not trusted either: a parser that a file has taken over can write anything.
The output is read with a size limit and checked before it becomes a document.
"""

import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Mapping
from pathlib import Path

from app.domain.common.characters import printable_text
from app.domain.common.errors import InvalidInputError
from app.domain.documents.parsed import ParsedDocument
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.parsing.confinement import KERNEL_LAYERS
from app.infrastructure.parsing.pdf import (
    PARSER_NAME,
    PARSER_VERSION,
    ParserLimits,
    PdfLayoutParser,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_ENV_PASSTHROUGH = ("SYSTEMROOT", "SYSTEMDRIVE", "LANG", "LC_ALL", "LD_LIBRARY_PATH")
_ENTRY_POINT = "app.infrastructure.parsing.sandbox_main"
_WORKSPACE_PREFIX = "research-parse-"
_MAX_RESULT_BYTES = 64 * 1024
_MAX_MESSAGE_LENGTH = 300
# A workspace this old belongs to a worker that was killed: no parser runs for this long.
_LEFTOVER_AGE_SECONDS = 6 * 60 * 60


class SandboxedPdfParser:
    def __init__(
        self,
        *,
        timeout_seconds: float = 120.0,
        memory_bytes: int = 1536 * 1024 * 1024,
        max_pages: int = 300,
        max_output_bytes: int = 256 * 1024 * 1024,
        require_kernel_isolation: bool = False,
        entry_point: str = _ENTRY_POINT,
    ) -> None:
        self._timeout = timeout_seconds
        self._memory = memory_bytes
        self._max_pages = max_pages
        self._max_output = max_output_bytes
        self._require_kernel = require_kernel_isolation
        self._entry_point = entry_point
        self._config_hash = PdfLayoutParser(ParserLimits(max_pages=max_pages)).config_hash

    @property
    def name(self) -> str:
        return PARSER_NAME

    @property
    def version(self) -> str:
        return PARSER_VERSION

    @property
    def config_hash(self) -> str:
        return self._config_hash

    def _environment(self) -> dict[str, str]:
        env = {key: os.environ[key] for key in _ENV_PASSTHROUGH if key in os.environ}
        env.update(
            PYTHONPATH=str(_BACKEND_ROOT),
            PYTHONHASHSEED="0",
            SANDBOX_MEMORY_BYTES=str(self._memory),
            SANDBOX_CPU_SECONDS=str(int(self._timeout) + 5),
            SANDBOX_OUTPUT_BYTES=str(self._max_output),
            SANDBOX_MAX_PAGES=str(self._max_pages),
            SANDBOX_REQUIRE_KERNEL="1" if self._require_kernel else "0",
        )
        return env

    def run(self, task: str, data: bytes) -> tuple[dict[str, object], Path]:
        """Run a sandbox task; returns its result and its output directory. The caller removes
        the directory's parent with :func:`remove_tree`. After a failure nothing is left."""
        workspace = Path(tempfile.mkdtemp(prefix=_WORKSPACE_PREFIX))
        try:
            output = workspace / "output"
            output.mkdir()
            source = workspace / "input.pdf"
            source.write_bytes(data)
            source.chmod(stat.S_IRUSR)
            exit_code = self._run_process(task, source, output)
            return self._result(output, exit_code), output
        except BaseException:
            remove_tree(workspace)
            raise

    def _run_process(self, task: str, source: Path, output: Path) -> int:
        # -P and -s: no module is loaded from the working or the user's directory.
        command = [
            sys.executable, "-P", "-s", "-B", "-m", self._entry_point,
            task, str(source), str(output),
        ]  # fmt: skip
        try:
            # What the process prints is dropped: it could be endless, and it could be text of
            # the document. Whatever matters is in its result file.
            completed = subprocess.run(  # noqa: S603 - fixed command, no shell, no user input
                command,
                cwd=output,
                env=self._environment(),
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise IngestionFailure(
                FailureClass.TIMEOUT, f"parsing took longer than {self._timeout:.0f} seconds"
            ) from error
        return completed.returncode

    @staticmethod
    def _result(output: Path, exit_code: int) -> dict[str, object]:
        content = _read_output(output / "result.json", _MAX_RESULT_BYTES)
        if content is None:
            # Killed by a resource limit, or crashed before it could report.
            raise IngestionFailure(
                FailureClass.PARSER_ERROR,
                f"the parser process ended without a result (exit code {exit_code})",
            )
        try:
            result = json.loads(content)
        except ValueError, RecursionError:
            result = None
        if not isinstance(result, dict):
            raise IngestionFailure(
                FailureClass.PARSER_ERROR, "the parser process returned an unreadable result"
            )
        return result

    def parse(self, data: bytes) -> ParsedDocument:
        result, output = self.run("parse", data)
        try:
            status = result.get("status")
            message = _message(result) or "the parser failed"
            if status == "invalid_input":
                raise IngestionFailure(FailureClass.INVALID_INPUT, message)
            if status == "not_isolated":
                # Nothing is wrong with the file: another worker may be able to parse it.
                raise IngestionFailure(
                    FailureClass.INTERNAL_ERROR, "the parser could not be isolated on this machine"
                )
            if status != "ok":
                raise IngestionFailure(FailureClass.PARSER_ERROR, message)
            artifact = _read_output(output / "document.json.gz", self._max_output)
            if artifact is None:
                raise IngestionFailure(
                    FailureClass.PARSER_ERROR, "the parser output is missing or too large"
                )
            try:
                return ParsedDocument.decode_untrusted(artifact, max_bytes=self._max_output)
            except InvalidInputError as error:
                raise IngestionFailure(FailureClass.PARSER_ERROR, str(error)) from error
        finally:
            remove_tree(output.parent)

    def isolation(self) -> frozenset[str]:
        """The layers of isolation this machine gives the parser. Raises when one is required
        and missing, so that a worker can refuse to start instead of failing every job."""
        result, output = self.run("isolation", b"")
        remove_tree(output.parent)
        if result.get("status") != "ok":
            raise ParserIsolationError(_message(result) or "the parser process does not start")
        layers = result.get("isolation")
        found = (
            frozenset(str(layer) for layer in layers) if isinstance(layers, list) else frozenset()
        )
        if self._require_kernel and not found >= KERNEL_LAYERS:
            raise ParserIsolationError("the parser process is not isolated by the kernel")
        return found


class ParserIsolationError(RuntimeError):
    """The parser process cannot run with the isolation the configuration requires."""


def _message(result: Mapping[str, object]) -> str:
    return printable_text(str(result.get("message") or ""))[:_MAX_MESSAGE_LENGTH]


def _read_output(path: Path, limit: int) -> bytes | None:
    """A regular file of at most ``limit`` bytes; None for anything else, such as a link."""
    try:
        if not stat.S_ISREG(path.lstat().st_mode):
            return None
        with path.open("rb") as file:
            content = file.read(limit + 1)
    except OSError:
        return None
    return content if len(content) <= limit else None


def remove_tree(directory: Path) -> None:
    """Remove a workspace with everything in it, without following links."""

    def make_removable(function: object, path: str, error: BaseException) -> None:
        # Windows does not remove read-only files, such as the input.
        Path(path).chmod(stat.S_IWUSR | stat.S_IRUSR, follow_symlinks=False)
        Path(path).unlink()

    for attempt in range(20):
        try:
            shutil.rmtree(directory, onexc=make_removable)
        except FileNotFoundError:
            return
        except OSError:
            # On Windows the files of a process that was just killed stay locked for a moment.
            if attempt == 19:
                raise
            time.sleep(0.1)
        else:
            return


def remove_leftovers(now: float | None = None) -> int:
    """Remove the workspaces of workers that were killed while a parser ran. They hold papers."""
    limit = (time.time() if now is None else now) - _LEFTOVER_AGE_SECONDS
    removed = 0
    for path in Path(tempfile.gettempdir()).glob(f"{_WORKSPACE_PREFIX}*"):
        if path.is_dir() and not path.is_symlink() and path.stat().st_mtime < limit:
            remove_tree(path)
            removed += 1
    return removed
