"""Encryption with age (https://age-encryption.org), as a stream.

Data goes from its source through the ``age`` program into the file; it is never on disk in the
clear. age authenticates every block and the end of the file, so a changed, shortened or
exchanged piece is an error and not wrong data.
"""

import hashlib
import os
import subprocess
import threading
from collections.abc import Iterator
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import IO, Protocol

from research_backup.errors import BackupError

BLOCK = 1024 * 1024


@dataclass(slots=True)
class Written:
    """The encrypted file, known once the stream was closed."""

    size: int = 0
    sha256: str = ""


class Cipher(Protocol):
    def encrypt(self, target: Path, written: Written) -> AbstractContextManager[IO[bytes]]: ...
    def decrypt(self, source: Path) -> AbstractContextManager[IO[bytes]]: ...


def hash_file(path: Path) -> Written:
    digest, size = hashlib.sha256(), 0
    with path.open("rb") as stream:
        while block := stream.read(BLOCK):
            digest.update(block)
            size += len(block)
    return Written(size, digest.hexdigest())


class Age:
    """``recipients`` can encrypt, ``identity`` can decrypt; a host normally has one of them."""

    def __init__(
        self,
        *,
        recipients: tuple[str, ...] = (),
        identity: Path | None = None,
        program: str = "age",
    ) -> None:
        self._recipients = recipients
        self._identity = identity
        self._program = program

    def _start(self, *arguments: str, stdin: int) -> subprocess.Popen[bytes]:
        try:
            return subprocess.Popen(  # noqa: S603 - arguments are keys and paths of the operator
                [self._program, *arguments],
                stdin=stdin,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        except FileNotFoundError as error:
            raise BackupError(
                f"the program {self._program!r} is not installed (https://age-encryption.org)"
            ) from error

    @contextmanager
    def encrypt(self, target: Path, written: Written) -> Iterator[IO[bytes]]:
        """A stream to write to. ``written`` is filled in when it closes."""
        arguments = [part for key in self._recipients for part in ("--recipient", key)]
        process = self._start("--encrypt", *arguments, stdin=subprocess.PIPE)
        assert process.stdin is not None  # noqa: S101 - a pipe above
        sink = _Sink(process, target)
        sink.start()
        try:
            yield process.stdin
            process.stdin.close()
        except BaseException as error:
            process.kill()
            sink.join()
            process.wait()
            if isinstance(error, OSError) and (failure := sink.failure or _said(process)):
                raise BackupError(f"could not write {target.name}: {failure}") from error
            raise
        sink.join()
        status = process.wait()
        if sink.failure is not None:
            raise BackupError(f"could not write {target.name}: {sink.failure}")
        if status != 0:
            raise BackupError(f"age could not encrypt {target.name}: {_said(process)}")
        written.size, written.sha256 = sink.size, sink.digest.hexdigest()

    @contextmanager
    def decrypt(self, source: Path) -> Iterator[IO[bytes]]:
        """A stream to read from. Read it to the end: only then is the whole file authentic."""
        assert self._identity is not None  # noqa: S101 - callers ask the settings for it first
        process = self._start(
            "--decrypt", "--identity", str(self._identity), str(source), stdin=subprocess.DEVNULL
        )
        assert process.stdout  # noqa: S101 - a pipe above
        try:
            yield process.stdout
        except BaseException as error:
            process.kill()
            process.wait()
            # A reader that finds the stream cut short reports that; the reason is age's message.
            if isinstance(error, Exception) and (said := _said(process)):
                raise BackupError(f"{source.name} cannot be decrypted: {said}") from error
            raise
        rest = process.stdout.read(1)
        status = process.wait()
        if status != 0:
            raise BackupError(f"{source.name} cannot be decrypted: {_said(process)}")
        if rest:
            raise BackupError(f"{source.name} holds more data than expected")


class _Sink(threading.Thread):
    """Moves the encrypted bytes to the file while the caller writes the plain ones."""

    def __init__(self, process: subprocess.Popen[bytes], target: Path) -> None:
        super().__init__(name="encrypted-output", daemon=True)
        self._process = process
        self._target = target
        self.digest = hashlib.sha256()
        self.size = 0
        self.failure: str | None = None

    def run(self) -> None:
        assert self._process.stdout  # noqa: S101 - opened with a pipe
        try:
            with self._target.open("wb") as file:
                while block := self._process.stdout.read(BLOCK):
                    file.write(block)
                    self.digest.update(block)
                    self.size += len(block)
                file.flush()
                os.fsync(file.fileno())
        except OSError as error:  # the backup disk is full or gone
            self.failure = error.strerror or type(error).__name__
            # Otherwise the writer would wait for ever on a pipe that nobody empties.
            self._process.kill()


def _said(process: subprocess.Popen[bytes]) -> str:
    """The first line age wrote about its failure, without its advice on reporting bugs."""
    if process.stderr is None or process.stderr.closed:
        return ""
    text = process.stderr.read().decode("utf-8", "replace")
    process.stderr.close()
    lines = [line.removeprefix("age: ").strip() for line in text.splitlines() if line.strip()]
    first = next((line for line in lines if not line.startswith("report unexpected")), "")
    return first.removeprefix("error: ")
