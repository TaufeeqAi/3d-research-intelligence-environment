"""Entry point of the parser sandbox process (ADR-020). Not imported by the application.

    python -s -m app.infrastructure.parsing.sandbox_main <task> <input file> <output directory>

Before it reads the input, the process makes itself unable to do anything but parse:

* an audit hook refuses network connections, name lookups, and starting other programs, for
  the rest of the process (audit hooks cannot be removed);
* on Linux and macOS, resource limits cap memory, CPU time, file size and open files.

It writes ``document.json.gz`` and ``result.json`` to the output directory. ``result.json``
holds ``{"status": "ok" | "invalid_input" | "parser_error", "message": ...}``.

Tasks: ``parse`` (the parser), ``network_probe`` (tries to connect; used by the test that proves
the sandbox has no network).
"""

import json
import os
import sys
from pathlib import Path
from typing import Any

_BLOCKED_EVENTS = (
    "socket.connect",
    "socket.bind",
    "socket.getaddrinfo",
    "socket.gethostbyname",
    "socket.sendto",
    "subprocess.Popen",
    "os.system",
    "os.exec",
    "os.posix_spawn",
    "os.spawn",
    "os.fork",
    "ctypes.dlopen",
)


def _deny(event: str, _: tuple[Any, ...]) -> None:
    if event.startswith(_BLOCKED_EVENTS):
        raise PermissionError(f"sandbox: {event} is not allowed")


def _limit_resources() -> None:
    if (
        sys.platform == "win32"
    ):  # pragma: no cover - no rlimits on Windows; the parent enforces time
        return
    import resource

    memory = int(os.environ.get("SANDBOX_MEMORY_BYTES", str(1536 * 1024 * 1024)))
    cpu = int(os.environ.get("SANDBOX_CPU_SECONDS", "120"))
    output = int(os.environ.get("SANDBOX_OUTPUT_BYTES", str(256 * 1024 * 1024)))
    resource.setrlimit(resource.RLIMIT_AS, (memory, memory))
    resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
    resource.setrlimit(resource.RLIMIT_FSIZE, (output, output))
    resource.setrlimit(resource.RLIMIT_NOFILE, (64, 64))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))


def _write_result(output: Path, status: str, message: str | None = None) -> None:
    (output / "result.json").write_text(json.dumps({"status": status, "message": message}))


def main(argv: list[str]) -> int:
    task, input_path, output_dir = argv
    output = Path(output_dir)
    # Imported before the hook so that loading the parser's own modules is not affected.
    from app.domain.ingestion.models import IngestionFailure
    from app.domain.vocabulary import FailureClass
    from app.infrastructure.parsing.pdf import ParserLimits, PdfLayoutParser

    _limit_resources()
    sys.addaudithook(_deny)

    if task == "network_probe":
        import socket

        try:
            socket.create_connection(("127.0.0.1", 9), timeout=1)
        except PermissionError as error:
            _write_result(output, "blocked", str(error))
            return 0
        except OSError as error:
            _write_result(output, "connection_failed", str(error))
            return 0
        _write_result(output, "connected")
        return 0

    if task != "parse":
        _write_result(output, "parser_error", f"unknown task {task}")
        return 2
    limits = ParserLimits(max_pages=int(os.environ.get("SANDBOX_MAX_PAGES", "300")))
    data = Path(input_path).read_bytes()
    try:
        document = PdfLayoutParser(limits).parse(data)
    except IngestionFailure as failure:
        status = (
            "invalid_input"
            if failure.failure_class is FailureClass.INVALID_INPUT
            else "parser_error"
        )
        _write_result(output, status, str(failure))
        return 0
    except MemoryError:
        _write_result(output, "parser_error", "the parser ran out of memory")
        return 0
    except RecursionError:
        _write_result(output, "invalid_input", "the PDF is nested too deeply")
        return 0
    (output / "document.json.gz").write_bytes(document.encode())
    _write_result(output, "ok")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
