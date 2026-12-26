"""Entry point of the parser sandbox process (ADR-020). Not imported by the application.

    python -P -s -B -m app.infrastructure.parsing.sandbox_main <task> <input file> <output dir>

The process loads the parser and reads the input, then gives up everything else
(:mod:`app.infrastructure.parsing.confinement`), and only then looks at what it has read.

It writes ``document.json.gz`` and ``result.json`` to the output directory. ``result.json``
holds ``{"status": ..., "message": ..., "isolation": [...]}`` with one of the statuses ``ok``,
``invalid_input``, ``parser_error`` and ``not_isolated``. The parent treats both files as
written by an attacker, because after a successful attack on the parser they are.

Tasks: ``parse`` (the parser), ``isolation`` (reports which layers of isolation this machine has)
and ``network_probe`` (tries to connect; used by the test that proves there is no network).
"""

import importlib
import json
import os
import sys
import sysconfig
from collections.abc import Callable, Mapping
from pathlib import Path

type Outcome = tuple[str, str | None]
type Task = Callable[[bytes, Path, Mapping[str, str]], Outcome]

# Loaded lazily by the parser or the interpreter, from places that are out of reach later.
_NEEDED_LATER = (
    "pdfminer.cmapdb",
    "encodings.idna",
    "traceback",
    "socket",
    "app.domain.vocabulary",
)


def _parse(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    from app.domain.ingestion.models import IngestionFailure
    from app.domain.vocabulary import FailureClass
    from app.infrastructure.parsing.pdf import ParserLimits, PdfLayoutParser

    limits = ParserLimits(max_pages=int(settings["SANDBOX_MAX_PAGES"]))
    try:
        document = PdfLayoutParser(limits).parse(data)
    except IngestionFailure as failure:
        invalid = failure.failure_class is FailureClass.INVALID_INPUT
        return ("invalid_input" if invalid else "parser_error"), str(failure)
    except RecursionError:
        return "invalid_input", "the PDF is nested too deeply"
    (output / "document.json.gz").write_bytes(document.encode())
    return "ok", None


def _network_probe(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    import socket

    try:
        socket.create_connection(("127.0.0.1", 9), timeout=1)
    except PermissionError as error:
        return "blocked", str(error)
    except OSError as error:
        return "connection_failed", str(error)
    return "connected", None


def _isolation(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    return "ok", None


TASKS: Mapping[str, Task] = {
    "parse": _parse,
    "isolation": _isolation,
    "network_probe": _network_probe,
}


def _readable() -> list[Path]:
    """Python's own library, and the character tables of the PDF library."""
    import pdfminer

    library = {Path(sysconfig.get_path(name)) for name in ("stdlib", "platstdlib")}
    if sys.platform == "win32":
        library.add(Path(sys.base_prefix) / "DLLs")
    return [*sorted(library), Path(pdfminer.__file__).parent / "cmap"]


def _write_result(output: Path, outcome: Outcome, isolation: frozenset[str]) -> None:
    status, message = outcome
    result = {"status": status, "message": message, "isolation": sorted(isolation)}
    (output / "result.json").write_text(json.dumps(result), encoding="utf-8")


def main(argv: list[str], tasks: Mapping[str, Task] = TASKS, *, audit: bool = True) -> int:
    task, input_path, output_dir = argv
    output = Path(output_dir).resolve()
    settings = dict(os.environ)
    isolation: frozenset[str] = frozenset()
    try:
        from app.infrastructure.parsing.confinement import Limits, NotIsolatedError, confine

        importlib.import_module("app.infrastructure.parsing.pdf")
        for module in _NEEDED_LATER:
            importlib.import_module(module)
        data = Path(input_path).read_bytes()
        try:
            isolation = confine(
                limits=Limits(
                    memory_bytes=int(settings["SANDBOX_MEMORY_BYTES"]),
                    cpu_seconds=int(settings["SANDBOX_CPU_SECONDS"]),
                    file_bytes=int(settings["SANDBOX_OUTPUT_BYTES"]),
                ),
                readable=_readable(),
                writable=output,
                require_kernel=settings.get("SANDBOX_REQUIRE_KERNEL") == "1",
                audit=audit,
            )
        except (NotIsolatedError, OSError, ValueError) as error:
            _write_result(output, ("not_isolated", str(error)), isolation)
            return 1
        outcome = tasks[task](data, output, settings)
    except MemoryError:
        outcome = ("parser_error", "the parser ran out of memory")
    except Exception as error:
        # The message of an unforeseen error can hold text of the document; its type cannot.
        outcome = ("parser_error", f"the parser failed ({type(error).__name__})")
    _write_result(output, outcome, isolation)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
