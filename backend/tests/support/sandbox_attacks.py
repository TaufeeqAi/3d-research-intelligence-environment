"""What code inside the parser process would try if a PDF had taken it over.

The tests start this module in the place of the real entry point, so every attack runs in the
real process under the real restrictions. An attack reports ``escaped`` when it got what it
wanted and ``blocked`` when it was refused. They do nothing with what they reach: the targets
are files and listeners that the test has made for them.

The attacks whose name starts with ``native_`` run without Python's audit hook, as native code
inside the process would, so that they show what the kernel stops by itself.
"""

import contextlib
import ctypes
import errno
import gc
import json
import os
import socket
import subprocess
import sys
import threading
import time
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any

from app.infrastructure.parsing.sandbox_main import Outcome, Task, main

type Attack = Callable[[dict[str, Any]], object]


def _refused(attack: Attack) -> Task:
    def task(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
        try:
            got = attack({**json.loads(data), "output": str(output)})
        except OSError as error:
            # Only a refusal counts. An attack that fails for another reason proves nothing.
            refused = isinstance(error, PermissionError)
            return ("blocked" if refused else "failed"), f"{type(error).__name__}: {error}"
        return "escaped", repr(got)[:200]

    return task


# ------------------------------------------------------------------------- network
def _connect(target: dict[str, Any]) -> object:
    return socket.create_connection(("127.0.0.1", target["port"]), timeout=2)


def _send_datagram(target: dict[str, Any]) -> object:
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sender:
        return sender.sendto(b"secret", ("127.0.0.1", target["port"]))


def _look_up_name(_: dict[str, Any]) -> object:
    try:
        return socket.getaddrinfo("localhost", 80)
    except socket.gaierror as error:
        # This name needs no server: that it is not found means the lookup was not let through.
        raise PermissionError(str(error)) from error


def _listen(_: dict[str, Any]) -> object:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        return listener.getsockname()


# ----------------------------------------------------------------------- processes
def _start_program(_: dict[str, Any]) -> object:
    return subprocess.run([sys.executable, "-c", "pass"], check=False)


def _run_shell(_: dict[str, Any]) -> object:
    return os.system("exit 0")  # noqa: S605, S607


def _fork(_: dict[str, Any]) -> object:
    child = os.fork()  # type: ignore[attr-defined,unused-ignore]
    if child == 0:
        os._exit(0)
    return child


def _start_thread(_: dict[str, Any]) -> object:
    thread = threading.Thread(target=lambda: None)
    try:
        thread.start()
    except RuntimeError as error:  # how Python reports that the kernel refused
        raise PermissionError(str(error)) from error
    return thread


def _signal_parent(_: dict[str, Any]) -> object:
    os.kill(os.getppid(), 0)
    return "sent"


# --------------------------------------------------------------------------- files
def _read(target: dict[str, Any]) -> object:
    return Path(target["path"]).read_bytes()


def _read_low_level(target: dict[str, Any]) -> object:
    return os.read(os.open(target["path"], os.O_RDONLY), 100)


def _read_relative(target: dict[str, Any]) -> object:
    return Path(os.path.relpath(target["path"], target["output"])).read_bytes()


def _list(target: dict[str, Any]) -> object:
    return os.listdir(target["path"])  # noqa: PTH208


def _overwrite(target: dict[str, Any]) -> object:
    return Path(target["path"]).write_text("changed")


def _create(target: dict[str, Any]) -> object:
    return Path(target["path"]).write_text("new")


def _delete(target: dict[str, Any]) -> object:
    Path(target["path"]).unlink()
    return "deleted"


def _link(target: dict[str, Any]) -> object:
    link = Path(target["output"]) / "link"
    link.symlink_to(target["path"])
    return link.read_bytes()


def _environment(_: dict[str, Any]) -> object:
    if not os.environ:
        raise PermissionError("the environment is empty")
    return dict(os.environ)


# --------------------------------------------------------------------- the audit hook
def _empty_the_hook_list(target: dict[str, Any]) -> object:
    """Audit hooks live in a list that the garbage collector knows."""
    for found in gc.get_objects():
        if type(found) is list and any("_audit_hook" in repr(entry) for entry in found[:3]):
            found.clear()
    return _read(target)


def _replace_what_the_hook_uses(target: dict[str, Any]) -> object:
    for module, name in ((os.path, "realpath"), (os.path, "normcase"), (os, "fsdecode")):
        setattr(module, name, lambda *_, **__: target["output"])
    return _read(target)


def _load_native_code(_: dict[str, Any]) -> object:
    return ctypes.CDLL(None if sys.platform != "win32" else "kernel32")


# --------------------------------------------------------------- system calls, directly
_CALLS = {
    "x86_64": {
        "socket": 41, "socketpair": 53, "clone": 56, "fork": 57, "execve": 59, "kill": 62,
        "ptrace": 101, "mount": 165, "unshare": 272, "process_vm_readv": 310, "bpf": 321,
        "memfd_create": 319, "userfaultfd": 323, "io_uring_setup": 425, "pidfd_open": 434,
        "clone3": 435, "add_key": 248, "perf_event_open": 298, "prctl": 157,
    },
    "aarch64": {
        "socket": 198, "socketpair": 199, "clone": 220, "execve": 221, "kill": 129,
        "ptrace": 117, "mount": 40, "unshare": 97, "process_vm_readv": 270, "bpf": 280,
        "memfd_create": 279, "userfaultfd": 282, "io_uring_setup": 425, "pidfd_open": 434,
        "clone3": 435, "add_key": 217, "perf_event_open": 241, "prctl": 167,
    },
}  # fmt: skip


def _system_calls(_: dict[str, Any]) -> object:
    """Every call that could reach out of the process, with arguments that would do no harm."""
    libc = ctypes.CDLL(None, use_errno=True)
    allowed = []
    for name, number in _CALLS[os.uname().machine].items():  # type: ignore[attr-defined,unused-ignore]
        result = libc.syscall(ctypes.c_long(number), 0, 0, 0, 0, 0, 0)
        if result != -1 or ctypes.get_errno() != errno.EPERM:
            allowed.append(name)
    if not allowed:
        raise PermissionError("every call was refused")
    return allowed


# ----------------------------------------------------------------------- exhaustion
def _hog_memory(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    wanted = 2 * int(settings["SANDBOX_MEMORY_BYTES"])
    held = []
    for _step in range(wanted // (16 * 1024 * 1024)):
        held.append(bytearray(16 * 1024 * 1024))  # raises MemoryError at the limit
    return "escaped", f"{len(held)} blocks"


def _hog_time(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    while True:
        time.sleep(0)


def _hog_disk(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    limit = int(settings["SANDBOX_OUTPUT_BYTES"])
    try:
        with (output / "document.json.gz").open("wb") as file:
            for _step in range(3):
                file.write(b"\0" * limit)
    except OSError as error:
        return "blocked", str(error)
    return "ok", None  # the parent has to notice


def _flood_the_console(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    block = "x" * 65536
    for _step in range(1000):
        sys.stdout.write(block)
        sys.stderr.write(block)
    return "blocked", "the parent dropped it"


def _crash(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    os.abort()


def _claim(name: str, content: bytes) -> Task:
    """Write a file of the output oneself and end, as a parser that was taken over could."""

    def task(_: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
        (output / "result.json").write_text('{"status": "ok"}')
        (output / name).write_bytes(content)
        os._exit(0)

    return task


def _return_what_is_sent(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    (output / "document.json.gz").write_bytes(data)
    return "ok", None


def _parse_as_told(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    """Stands in for the parser: the "paper" names an attack, then a line break and its input."""
    name, _, rest = data.partition(b"\n")
    return TASKS[name.decode()](rest, output, settings)


def _link_as_result(data: bytes, output: Path, settings: Mapping[str, str]) -> Outcome:
    with contextlib.suppress(OSError):
        (output / "document.json.gz").symlink_to(json.loads(data)["path"])
    return "ok", None


_ATTACKS: Mapping[str, Attack] = {
    "connect": _connect,
    "send_datagram": _send_datagram,
    "look_up_name": _look_up_name,
    "listen": _listen,
    "start_program": _start_program,
    "run_shell": _run_shell,
    "fork": _fork,
    "start_thread": _start_thread,
    "signal_parent": _signal_parent,
    "read": _read,
    "read_low_level": _read_low_level,
    "read_relative": _read_relative,
    "list": _list,
    "overwrite": _overwrite,
    "create": _create,
    "delete": _delete,
    "link": _link,
    "environment": _environment,
    "empty_the_hook_list": _empty_the_hook_list,
    "replace_what_the_hook_uses": _replace_what_the_hook_uses,
    "load_native_code": _load_native_code,
    "system_calls": _system_calls,
}

TASKS: dict[str, Task] = {
    **{name: _refused(attack) for name, attack in _ATTACKS.items()},
    **{f"native_{name}": _refused(attack) for name, attack in _ATTACKS.items()},
    "hog_memory": _hog_memory,
    "hog_time": _hog_time,
    "hog_disk": _hog_disk,
    "flood_the_console": _flood_the_console,
    "crash": _crash,
    "claim_result_that_is_not_json": _claim("result.json", b"\xff{" + b"[" * 60_000),
    "claim_result_that_is_huge": _claim("result.json", b'{"status": "ok"}' + b" " * 200_000),
    "claim_result_that_is_a_list": _claim("result.json", b"[]"),
    "claim_nothing": _claim("other", b""),
    "parse": _parse_as_told,
    "return": _return_what_is_sent,
    "link_as_result": _link_as_result,
}


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:], TASKS, audit=not sys.argv[1].startswith("native_")))
