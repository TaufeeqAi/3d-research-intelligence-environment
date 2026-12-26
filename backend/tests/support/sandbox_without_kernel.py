"""The parser's entry point on a machine whose kernel offers no isolation."""

import sys

from app.infrastructure.parsing import confinement, sandbox_main

if __name__ == "__main__":
    confinement._limit_files = lambda *_: False
    confinement._limit_system_calls = lambda *_: False
    sys.exit(sandbox_main.main(sys.argv[1:]))
