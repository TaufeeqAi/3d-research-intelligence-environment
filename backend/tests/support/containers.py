"""Containers that a test starts, stops and removes itself.

For the tests that need a real service to go away (tests/resilience). Every container has a name of
its own and an unused port, so nothing that already runs on the machine is touched.
"""

import socket
import subprocess
import time
from collections.abc import Callable, Sequence
from uuid import uuid4

LABEL = "research-resilience-test"


def docker(*arguments: str, check: bool = True) -> subprocess.CompletedProcess[str]:
    result = subprocess.run(  # noqa: S603 - docker with arguments of the tests
        ["docker", *arguments],  # noqa: S607
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )
    if check and result.returncode != 0:
        raise RuntimeError(f"docker {arguments[0]} failed: {result.stderr.strip()}")
    return result


def unused_port() -> int:
    """Fixed for the life of the container: a port chosen by Docker changes at every start."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return int(probe.getsockname()[1])


def until(what: str, condition: Callable[[], bool], seconds: float = 300) -> None:
    end = time.monotonic() + seconds
    while not condition():
        if time.monotonic() > end:
            raise AssertionError(f"{what}: not within {seconds:.0f} s")
        time.sleep(0.25)


class Service:
    def __init__(
        self,
        image: str,
        port: int,
        *,
        environment: dict[str, str] | None = None,
        options: Sequence[str] = (),
        command: Sequence[str] = (),
    ) -> None:
        self.name = f"{LABEL}-{uuid4().hex[:8]}"
        self.port = unused_port()
        arguments = ["run", "--detach", "--name", self.name, "--label", LABEL]
        arguments += ["--publish", f"127.0.0.1:{self.port}:{port}"]
        for key, value in (environment or {}).items():
            arguments += ["--env", f"{key}={value}"]
        docker(*arguments, *options, image, *command)

    def run(self, *command: str) -> subprocess.CompletedProcess[str]:
        return docker("exec", self.name, *command, check=False)

    def kill(self) -> None:
        """Gone at once, like a crash or a lost machine."""
        docker("kill", self.name)

    def start(self) -> None:
        docker("start", self.name)

    def freeze(self) -> None:
        """Still there and still accepting connections, but it never answers."""
        docker("pause", self.name)

    def thaw(self) -> None:
        docker("unpause", self.name)

    def remove(self) -> None:
        docker("rm", "--force", "--volumes", self.name, check=False)
