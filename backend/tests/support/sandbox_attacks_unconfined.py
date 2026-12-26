"""The attacks in a process without any restriction, for what only the parent can stop: a parser
that has broken out of its restrictions can still only answer through its output directory."""

import sys

from app.infrastructure.parsing import confinement, sandbox_main
from tests.support.sandbox_attacks import TASKS


def _apply_nothing(**_: object) -> frozenset[str]:
    return frozenset()


if __name__ == "__main__":
    confinement.confine = _apply_nothing
    sys.exit(sandbox_main.main(sys.argv[1:], TASKS))
