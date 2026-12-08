"""Runs the PDF parser in a separate, restricted process (ADR-020).

The child process gets the input as a read-only file and one writable output directory, a minimal
environment (no database URLs, no provider keys), a wall-clock timeout enforced here, and the
restrictions it applies to itself in :mod:`sandbox_main`. A crash, a hang or a resource bomb in the
parser therefore costs one failed job, not the worker.

In a container deployment the worker should additionally run the sandbox with no network
namespace; the audit hook is the in-process guarantee that holds everywhere.
"""

import contextlib
import json
import os
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

from app.domain.documents.parsed import ParsedDocument
from app.domain.ingestion.models import IngestionFailure
from app.domain.vocabulary import FailureClass
from app.infrastructure.parsing.pdf import (
    PARSER_NAME,
    PARSER_VERSION,
    ParserLimits,
    PdfLayoutParser,
)

_BACKEND_ROOT = Path(__file__).resolve().parents[3]
_ENV_PASSTHROUGH = ("PATH", "SYSTEMROOT", "SYSTEMDRIVE", "TEMP", "TMP", "LANG", "LC_ALL")


class SandboxedPdfParser:
    def __init__(
        self,
        *,
        timeout_seconds: float = 120.0,
        memory_bytes: int = 1536 * 1024 * 1024,
        max_pages: int = 300,
        max_output_bytes: int = 256 * 1024 * 1024,
    ) -> None:
        self._timeout = timeout_seconds
        self._memory = memory_bytes
        self._max_pages = max_pages
        self._max_output = max_output_bytes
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
            PYTHONDONTWRITEBYTECODE="1",
            PYTHONHASHSEED="0",
            SANDBOX_MEMORY_BYTES=str(self._memory),
            SANDBOX_CPU_SECONDS=str(int(self._timeout) + 5),
            SANDBOX_OUTPUT_BYTES=str(self._max_output),
            SANDBOX_MAX_PAGES=str(self._max_pages),
        )
        return env

    def run(self, task: str, data: bytes) -> tuple[dict[str, object], Path]:
        """Run a sandbox task; returns its result and its output directory (caller cleans up)."""
        workspace = Path(tempfile.mkdtemp(prefix="research-parse-"))
        source = workspace / "input.pdf"
        output = workspace / "output"
        output.mkdir()
        source.write_bytes(data)
        source.chmod(stat.S_IRUSR)
        command = [
            sys.executable, "-s", "-B", "-m", "app.infrastructure.parsing.sandbox_main",
            task, str(source), str(output),
        ]  # fmt: skip
        try:
            completed = subprocess.run(  # noqa: S603 - fixed command, no shell, no user input
                command,
                cwd=_BACKEND_ROOT,
                env=self._environment(),
                stdin=subprocess.DEVNULL,
                capture_output=True,
                timeout=self._timeout,
                check=False,
            )
        except subprocess.TimeoutExpired as error:
            raise IngestionFailure(
                FailureClass.TIMEOUT, f"parsing took longer than {self._timeout:.0f} seconds"
            ) from error
        result_file = output / "result.json"
        if not result_file.is_file():
            # Killed by a resource limit, or crashed before it could report.
            raise IngestionFailure(
                FailureClass.PARSER_ERROR,
                f"the parser process ended without a result (exit code {completed.returncode})",
                stderr=completed.stderr.decode("utf-8", "replace")[-500:],
            )
        return json.loads(result_file.read_text()), output

    def parse(self, data: bytes) -> ParsedDocument:
        result, output = self.run("parse", data)
        try:
            status = result.get("status")
            message = str(result.get("message") or "the parser failed")
            if status == "invalid_input":
                raise IngestionFailure(FailureClass.INVALID_INPUT, message)
            if status != "ok":
                raise IngestionFailure(FailureClass.PARSER_ERROR, message)
            artifact = output / "document.json.gz"
            if artifact.stat().st_size > self._max_output:
                raise IngestionFailure(FailureClass.PARSER_ERROR, "the parser output is too large")
            return ParsedDocument.decode(artifact.read_bytes())
        finally:
            remove_tree(output.parent)


def remove_tree(directory: Path) -> None:
    for path in sorted(directory.rglob("*"), reverse=True):
        try:
            if path.is_file():
                path.chmod(stat.S_IWUSR | stat.S_IRUSR)
                path.unlink()
            else:
                path.rmdir()
        except OSError:  # pragma: no cover - best effort cleanup of a temporary directory
            pass
    with contextlib.suppress(OSError):
        directory.rmdir()
