"""What the parser process gives up before it touches a file from outside (ADR-020).

The process that runs a PDF library on a hostile file must be worth nothing to whoever takes it
over: no network, no other programs, no files but its own output, and a ceiling on memory and
time. Two independent layers do this.

* The kernel, on Linux: Landlock limits which files can be opened, and a seccomp filter refuses
  every system call that parsing does not need, so there are no sockets and no new processes even
  for native code running inside the process. Neither needs privileges, and neither can be undone.
* Python's audit hook, on every platform. It stops Python code, such as a library that does
  something unexpected with what it finds in a file. It does not stop native code, and it is all
  there is on Windows and macOS besides the resource limits. Those are platforms for development.

``confine`` reports which layers it applied, and refuses to go on without the kernel's when they
are required, as they are in production.
"""

import ctypes
import errno
import os
import platform
import struct
import sys
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Layers, as reported to the parent process.
RESOURCE_LIMITS = "resource_limits"
FILE_ACCESS = "kernel_file_access"
SYSTEM_CALLS = "kernel_system_calls"
AUDIT_HOOK = "audit_hook"
KERNEL_LAYERS = frozenset({FILE_ACCESS, SYSTEM_CALLS})


class NotIsolatedError(RuntimeError):
    """This machine cannot confine the parser as the configuration requires."""


@dataclass(frozen=True, slots=True)
class Limits:
    memory_bytes: int
    cpu_seconds: int
    file_bytes: int


def confine(
    *,
    limits: Limits,
    readable: Sequence[Path],
    writable: Path,
    require_kernel: bool,
    audit: bool = True,
) -> frozenset[str]:
    """Give up everything but reading ``readable`` and writing files into ``writable``.

    ``audit`` is only turned off by the tests that attack the kernel's layer on its own.
    """
    readable = [path.resolve() for path in readable if path.exists()]
    writable = writable.resolve()
    os.chdir(writable)
    os.environ.clear()
    applied: set[str] = set()
    if _limit_resources(limits):
        applied.add(RESOURCE_LIMITS)
    if sys.platform == "linux":
        libc = ctypes.CDLL(None, use_errno=True)
        if _limit_files(libc, readable, writable):
            applied.add(FILE_ACCESS)
        if _limit_system_calls(libc):
            applied.add(SYSTEM_CALLS)
    if require_kernel and not applied >= KERNEL_LAYERS:
        missing = ", ".join(sorted(KERNEL_LAYERS - applied))
        raise NotIsolatedError(f"not available on this machine: {missing}")
    if audit:
        sys.addaudithook(_audit_hook(readable, writable))
        applied.add(AUDIT_HOOK)
    return frozenset(applied)


# ------------------------------------------------------------------- resource limits
def _limit_resources(limits: Limits) -> bool:
    if sys.platform == "win32":
        return _join_limited_job(limits)
    import resource

    for kind, value in (
        (resource.RLIMIT_AS, limits.memory_bytes),
        (resource.RLIMIT_CPU, limits.cpu_seconds),
        (resource.RLIMIT_FSIZE, limits.file_bytes),
        (resource.RLIMIT_NOFILE, 64),
        (resource.RLIMIT_CORE, 0),
    ):
        try:
            resource.setrlimit(kind, (value, value))
        except OSError, ValueError:
            if kind == resource.RLIMIT_AS and sys.platform == "darwin":
                continue  # macOS does not limit address space
            raise
    return True


def _join_limited_job(limits: Limits) -> bool:
    """Put this process into a Windows job of one process with a memory and time limit."""
    if sys.platform != "win32":  # pragma: no cover - for the type checker
        return False
    from ctypes import wintypes

    class BasicLimits(ctypes.Structure):
        _fields_ = (
            ("PerProcessUserTimeLimit", ctypes.c_int64),
            ("PerJobUserTimeLimit", ctypes.c_int64),
            ("LimitFlags", wintypes.DWORD),
            ("MinimumWorkingSetSize", ctypes.c_size_t),
            ("MaximumWorkingSetSize", ctypes.c_size_t),
            ("ActiveProcessLimit", wintypes.DWORD),
            ("Affinity", ctypes.c_size_t),
            ("PriorityClass", wintypes.DWORD),
            ("SchedulingClass", wintypes.DWORD),
        )

    class ExtendedLimits(ctypes.Structure):
        _fields_ = (
            ("BasicLimitInformation", BasicLimits),
            ("IoInfo", ctypes.c_uint64 * 6),
            ("ProcessMemoryLimit", ctypes.c_size_t),
            ("JobMemoryLimit", ctypes.c_size_t),
            ("PeakProcessMemoryUsed", ctypes.c_size_t),
            ("PeakJobMemoryUsed", ctypes.c_size_t),
        )

    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateJobObjectW.restype = wintypes.HANDLE
    kernel.CreateJobObjectW.argtypes = (ctypes.c_void_p, wintypes.LPCWSTR)
    kernel.SetInformationJobObject.argtypes = (
        wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD
    )  # fmt: skip
    kernel.AssignProcessToJobObject.argtypes = (wintypes.HANDLE, wintypes.HANDLE)
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    kernel.CloseHandle.argtypes = (wintypes.HANDLE,)

    process_time, active_process, die_on_exception, process_memory = 0x2, 0x8, 0x400, 0x100
    information = ExtendedLimits()
    basic = information.BasicLimitInformation
    basic.LimitFlags = process_time | active_process | die_on_exception | process_memory
    basic.PerProcessUserTimeLimit = limits.cpu_seconds * 10_000_000  # in units of 100 ns
    basic.ActiveProcessLimit = 1
    information.ProcessMemoryLimit = limits.memory_bytes
    extended_limit_information = 9
    job = kernel.CreateJobObjectW(None, None)
    if not job:
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        if not kernel.SetInformationJobObject(
            job, extended_limit_information, ctypes.byref(information), ctypes.sizeof(information)
        ) or not kernel.AssignProcessToJobObject(job, kernel.GetCurrentProcess()):
            raise ctypes.WinError(ctypes.get_last_error())
    finally:
        # The job lives as long as the process in it; without a handle its limits are final.
        kernel.CloseHandle(job)
    return True


# --------------------------------------------------------------------------- Landlock
_LANDLOCK_CREATE_RULESET, _LANDLOCK_ADD_RULE, _LANDLOCK_RESTRICT_SELF = 444, 445, 446
_LANDLOCK_VERSION_FLAG = 1
_RULE_PATH_BENEATH = 1
_PR_SET_NO_NEW_PRIVS, _PR_SET_SECCOMP = 38, 22

_WRITE_FILE, _READ_FILE, _READ_DIR = 1 << 1, 1 << 2, 1 << 3
_MAKE_REGULAR = 1 << 8
_TRUNCATE = 1 << 14
# How many kinds of file access, of network access and of scopes each version can refuse.
_FILE_RIGHTS = {1: 13, 2: 14, 3: 15, 4: 15}
_LATEST_FILE_RIGHTS = 16


def _call(libc: ctypes.CDLL, number: int, *arguments: object) -> int:
    return int(libc.syscall(ctypes.c_long(number), *arguments))


def _refuse_new_privileges(libc: ctypes.CDLL) -> None:
    if libc.prctl(_PR_SET_NO_NEW_PRIVS, 1, 0, 0, 0) != 0:
        raise OSError(ctypes.get_errno(), "no_new_privs was refused")


def _limit_files(libc: ctypes.CDLL, readable: Iterable[Path], writable: Path) -> bool:
    """Refuse every file but the given ones, with the kernel's Landlock."""
    version = _call(libc, _LANDLOCK_CREATE_RULESET, None, 0, _LANDLOCK_VERSION_FLAG)
    if version < 1:
        return False  # an old kernel, or one started without it
    files = (1 << _FILE_RIGHTS.get(version, _LATEST_FILE_RIGHTS)) - 1
    fields = [files]
    if version >= 4:
        fields.append(0b11)  # binding and connecting TCP ports
    if version >= 6:
        fields.append(0b11)  # abstract sockets and signals to processes outside
    rules = struct.pack(f"{len(fields)}Q", *fields)
    ruleset = _call(libc, _LANDLOCK_CREATE_RULESET, rules, ctypes.c_size_t(len(rules)), 0)
    if ruleset < 0:
        return False
    try:
        for path in readable:
            _allow(libc, ruleset, path, files & (_READ_FILE | _READ_DIR))
        _allow(
            libc, ruleset, writable,
            files & (_READ_FILE | _READ_DIR | _WRITE_FILE | _MAKE_REGULAR | _TRUNCATE),
        )  # fmt: skip
        _refuse_new_privileges(libc)
        return _call(libc, _LANDLOCK_RESTRICT_SELF, ruleset, 0) == 0
    finally:
        os.close(ruleset)


def _allow(libc: ctypes.CDLL, ruleset: int, path: Path, access: int) -> None:
    if sys.platform != "linux":  # pragma: no cover - for the type checker
        return
    parent = os.open(path, os.O_PATH | os.O_CLOEXEC)
    try:
        rule = struct.pack("=Qi", access, parent)
        if _call(libc, _LANDLOCK_ADD_RULE, ruleset, _RULE_PATH_BENEATH, rule, 0) != 0:
            raise OSError(ctypes.get_errno(), "a Landlock rule was refused")
    finally:
        os.close(parent)


# ---------------------------------------------------------------------------- seccomp
@dataclass(frozen=True, slots=True)
class _Architecture:
    audit: int
    calls: tuple[int, ...]


# What a running interpreter needs to read and write open files, manage its memory, tell the
# time and end. Everything that is not here fails with "operation not permitted": sockets, new
# processes and threads, signals to others, tracing, io_uring, namespaces, keys, devices.
_ARCHITECTURES = {
    "x86_64": _Architecture(
        0xC000003E,
        (
            0, 1, 2, 3, 4, 5, 6, 8,  # read write open close stat fstat lstat lseek
            9, 10, 11, 12, 25, 28,  # mmap mprotect munmap brk mremap madvise
            13, 14, 15, 131,  # rt_sigaction rt_sigprocmask rt_sigreturn sigaltstack
            17, 18, 19, 20, 21,  # pread64 pwrite64 readv writev access
            24, 35, 202, 204, 230,  # sched_yield nanosleep futex sched_getaffinity clock_nanosleep
            32, 72, 77, 78, 79, 89,  # dup fcntl ftruncate getdents getcwd readlink
            39, 96, 97, 102, 104, 107, 108, 186,  # getpid gettimeofday getrlimit get*id gettid
            60, 231, 218, 273, 334,  # exit exit_group set_tid_address set_robust_list rseq
            217, 228, 229, 318,  # getdents64 clock_gettime clock_getres getrandom
            257, 262, 267, 269, 332, 439,  # openat newfstatat readlinkat faccessat statx faccessat2
        ),
    ),
    "aarch64": _Architecture(
        0xC00000B7,
        (
            17, 23, 25, 46, 48, 56, 57,  # getcwd dup fcntl ftruncate faccessat openat close
            61, 62, 63, 64, 65, 66, 67, 68,  # getdents64 lseek read write readv writev p*64
            78, 79, 80, 291, 439,  # readlinkat newfstatat fstat statx faccessat2
            93, 94, 96, 98, 99, 293,  # exit exit_group set_tid_address futex set_robust_list rseq
            101, 113, 114, 115, 123, 124, 169,  # nanosleep clock_* sched_* gettimeofday
            132, 134, 135, 139,  # sigaltstack rt_sigaction rt_sigprocmask rt_sigreturn
            163, 172, 174, 175, 176, 177, 178,  # getrlimit getpid get*id gettid
            214, 215, 216, 222, 226, 233, 278,  # brk munmap mremap mmap mprotect madvise getrandom
        ),
    ),
}  # fmt: skip

_SECCOMP_MODE_FILTER = 2
_KILL_PROCESS, _FAIL, _ALLOW = 0x80000000, 0x00050000, 0x7FFF0000
_LOAD_WORD, _JUMP_IF_EQUAL, _RETURN = 0x20, 0x15, 0x06
_OFFSET_OF_NUMBER, _OFFSET_OF_ARCHITECTURE = 0, 4


def _limit_system_calls(libc: ctypes.CDLL) -> bool:
    """Refuse every system call that is not needed, with a seccomp filter."""
    architecture = _ARCHITECTURES.get(platform.machine())
    if architecture is None:
        return False
    program = _filter_program(architecture)
    code = ctypes.create_string_buffer(program, len(program))

    class Program(ctypes.Structure):
        _fields_ = (("length", ctypes.c_ushort), ("code", ctypes.c_void_p))

    description = Program(len(program) // 8, ctypes.cast(code, ctypes.c_void_p))
    _refuse_new_privileges(libc)
    applied = libc.prctl(_PR_SET_SECCOMP, _SECCOMP_MODE_FILTER, ctypes.byref(description), 0, 0)
    return int(applied) == 0


def _filter_program(architecture: _Architecture) -> bytes:
    """The filter as instructions of (operation, jump if true, jump if false, operand)."""
    count = len(architecture.calls)
    instructions = [
        (_LOAD_WORD, 0, 0, _OFFSET_OF_ARCHITECTURE),
        # The same number means another call under another architecture.
        (_JUMP_IF_EQUAL, 1, 0, architecture.audit),
        (_RETURN, 0, 0, _KILL_PROCESS),
        (_LOAD_WORD, 0, 0, _OFFSET_OF_NUMBER),
        *(
            (_JUMP_IF_EQUAL, count - index, 0, number)
            for index, number in enumerate(architecture.calls)
        ),
        (_RETURN, 0, 0, _FAIL | errno.EPERM),
        (_RETURN, 0, 0, _ALLOW),
    ]
    return b"".join(struct.pack("=HBBI", *instruction) for instruction in instructions)


# ------------------------------------------------------------------------- audit hook
# Everything that starts something, reaches out, or changes files other than by writing them.
_REFUSED_EVENTS = (
    "socket.", "ssl.", "urllib.", "http.", "ftplib.", "smtplib.", "subprocess.", "pty.",
    "os.system", "os.exec", "os.posix_spawn", "os.spawn", "os.fork", "os.startfile", "os.kill",
    "os.putenv", "os.unsetenv", "os.add_dll_directory",
    "os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.link", "os.symlink", "os.truncate",
    "os.chmod", "os.chown", "os.chflags", "os.lockf", "os.utime", "os.setxattr", "os.removexattr",
    "os.mkfifo", "os.mknod", "shutil.", "tempfile.",
    "ctypes.", "winreg.", "_winapi.", "msvcrt.", "syslog.", "signal.pthread_kill",
    # Python code can use these to find the list of audit hooks and empty it.
    "gc.get_objects", "gc.get_referrers", "gc.get_referents",
    "sys.addaudithook", "sys.remote_exec",
    "_thread.start_new_thread", "_thread.start_joinable_thread",
)  # fmt: skip
_LISTING_EVENTS = frozenset({"os.listdir", "os.scandir", "os.walk", "os.fwalk", "glob.glob"})
_WRITING_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND


def _audit_hook(readable: Sequence[Path], writable: Path) -> Callable[[str, tuple[Any, ...]], None]:
    output = os.path.normcase(writable)
    inputs = tuple(os.path.normcase(path) for path in readable)
    # Bound here, so that the hook does not look up names that other code could replace.
    normcase, realpath, fsdecode = os.path.normcase, os.path.realpath, os.fsdecode
    separator = os.sep

    def within(path: str, directories: tuple[str, ...]) -> bool:
        return any(
            path == directory or path.startswith(directory.rstrip(separator) + separator)
            for directory in directories
        )

    def check_path(event: str, path: object, *, writing: bool) -> None:
        if isinstance(path, int):
            return  # a file that is open already
        if path is None:
            path = "."
        if isinstance(path, (str, bytes)):
            full = normcase(realpath(fsdecode(path)))
            if within(full, (output,) if writing else (output, *inputs)):
                return
        raise PermissionError(f"sandbox: {event} is not allowed there")

    def hook(event: str, arguments: tuple[Any, ...]) -> None:
        if event == "open":
            path, _, flags = arguments
            writing = not isinstance(flags, int) or bool(flags & _WRITING_FLAGS)
            check_path(event, path, writing=writing)
        elif event in _LISTING_EVENTS:
            check_path(event, arguments[0] if arguments else None, writing=False)
        elif event.startswith(_REFUSED_EVENTS):
            raise PermissionError(f"sandbox: {event} is not allowed")

    return hook
