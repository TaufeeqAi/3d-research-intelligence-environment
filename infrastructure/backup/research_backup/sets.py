"""The layout of a set, and reading one back with every check there is.

    20261224T031500Z-9f2c41/
      set.json               plain: format, times, schema revision, counts, a checksum per file
      manifest.json.age      row counts, the schema's security rules, every stored file's checksum
      database.dump.age      pg_dump, custom format
      objects-00000.tar.age  the stored files, in parts
      verified.json          written later: when and how the set was checked

``set.json`` is readable without the key, so an operator can list sets and find a damaged one, and
says nothing about anybody's papers. Its own checksum, the set's *digest*, is in the status file
and in the output of ``create``: whoever can write to the backup storage could put a set of their
own there, encrypted with the public key, and only the digest from another place tells it apart.
"""

import hashlib
import json
import os
import re
import tarfile
from collections.abc import Iterator, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

from research_backup.crypto import Cipher, Written, hash_file
from research_backup.errors import BackupError, RefusedError
from research_backup.retention import SetFacts

FORMAT = 1
HEADER = "set.json"
MANIFEST = "manifest.json.age"
DUMP = "database.dump.age"
VERIFIED = "verified.json"
PARTIAL = ".partial-"
MEDIA_TYPE = "RESEARCH.media_type"

_SET_ID = re.compile(r"^\d{8}T\d{6}Z-[0-9a-f]{6}$")
_PART = re.compile(r"^objects-\d{5}\.tar\.age$")
_SHA256 = re.compile(r"^[0-9a-f]{64}$")


def part_name(number: int) -> str:
    return f"objects-{number:05d}.tar.age"


@dataclass(frozen=True, slots=True)
class SetFile:
    name: str
    size: int
    sha256: str


@dataclass(frozen=True, slots=True)
class Header:
    set_id: str
    # When the backup started, and the moment the data is from (the database snapshot).
    created_at: str
    data_as_of: str
    schema_revision: str
    objects: int
    object_bytes: int
    # How many records refer to a file that was missing or damaged. 0 in a complete set.
    problems: int
    files: tuple[SetFile, ...]
    format: int = FORMAT

    @property
    def created(self) -> datetime:
        return datetime.fromisoformat(self.created_at)

    @property
    def parts(self) -> tuple[str, ...]:
        return tuple(file.name for file in self.files if _PART.fullmatch(file.name))

    @property
    def encrypted_bytes(self) -> int:
        return sum(file.size for file in self.files)


@dataclass(frozen=True, slots=True)
class StoredFile:
    """One object as it was copied."""

    key: str
    sha256: str
    size: int
    media_type: str
    part: str


@dataclass(frozen=True, slots=True)
class Manifest:
    set_id: str
    data_as_of: str
    schema_revision: str
    # Name of the schema's owner, server version, row counts, roles, security rules.
    database: dict[str, Any]
    objects: tuple[StoredFile, ...]
    # Files the database refers to that were missing or damaged when the backup was made.
    problems: tuple[dict[str, Any], ...] = ()
    # Files that were deleted, together with their records, while the backup ran.
    deleted_meanwhile: tuple[str, ...] = ()
    # What has to be built again for each workspace.
    community_workspaces: tuple[str, ...] = ()
    credential_key_ids: tuple[str, ...] = ()
    extra: dict[str, Any] = field(default_factory=dict)

    def encode(self) -> bytes:
        return json.dumps(asdict(self), sort_keys=True).encode()

    @classmethod
    def decode(cls, data: bytes) -> Manifest:
        try:
            value = json.loads(data)
            objects = tuple(StoredFile(**item) for item in value.pop("objects"))
            for name in ("problems", "deleted_meanwhile", "community_workspaces",
                         "credential_key_ids"):  # fmt: skip
                value[name] = tuple(value[name])
            return cls(objects=objects, **value)
        except (ValueError, TypeError, KeyError) as error:
            raise BackupError("the manifest of the set cannot be read") from error


# ------------------------------------------------------------------------------- the header
def write_header(folder: Path, header: Header) -> str:
    """Write ``set.json`` and return the digest of the set."""
    data = (json.dumps(asdict(header), indent=2) + "\n").encode()
    write_durably(folder / HEADER, data)
    return hashlib.sha256(data).hexdigest()


def read_header(folder: Path) -> tuple[Header, str]:
    """The header and the digest of a set. The content is not trusted: it is only a file."""
    try:
        data = (folder / HEADER).read_bytes()
    except OSError as error:
        raise RefusedError(f"{folder.name} is not a backup set: it has no {HEADER}") from error
    try:
        value = json.loads(data)
        version = value["format"]
        if version != FORMAT:
            raise RefusedError(
                f"the set has format {version}, this tool reads format {FORMAT}; "
                "use the version of the tool that made it"
            )
        files = tuple(SetFile(**item) for item in value.pop("files"))
        header = Header(files=files, **value)
        _ = header.created
    except (ValueError, TypeError, KeyError) as error:
        raise RefusedError(f"{HEADER} of {folder.name} cannot be read") from error
    names = [file.name for file in files]
    if (
        not _SET_ID.fullmatch(header.set_id)
        or len(set(names)) != len(names)
        or not {MANIFEST, DUMP} <= set(names)
        or not all(name in {MANIFEST, DUMP} or _PART.fullmatch(name) for name in names)
        or not all(_SHA256.fullmatch(file.sha256) for file in files)
    ):
        raise RefusedError(f"{HEADER} of {folder.name} does not describe a set")
    return header, hashlib.sha256(data).hexdigest()


def write_durably(path: Path, data: bytes) -> None:
    """Replace a small file so that a reader or a crash sees the old one or the new one."""
    temporary = path.with_name(path.name + ".new")
    with temporary.open("wb") as file:
        file.write(data)
        file.flush()
        os.fsync(file.fileno())
    # Nothing written here is secret, and monitoring or the next run may be another user.
    temporary.chmod(0o644)
    temporary.replace(path)


# --------------------------------------------------------------------------------- checking
def check_files(folder: Path, header: Header) -> None:
    """Every file is there and unchanged. Needs no key."""
    for file in header.files:
        path = folder / file.name
        if not path.is_file():
            raise RefusedError(f"the set is not whole: {file.name} is missing")
        found = hash_file(path)
        if (found.size, found.sha256) != (file.size, file.sha256):
            raise RefusedError(
                f"the set is damaged: {file.name} does not have its recorded checksum"
            )


def read_manifest(folder: Path, header: Header, cipher: Cipher) -> Manifest:
    try:
        with cipher.decrypt(folder / MANIFEST) as stream:
            manifest = Manifest.decode(stream.read())
    except BackupError as error:
        raise RefusedError(str(error)) from error
    same = (
        manifest.set_id == header.set_id
        and manifest.schema_revision == header.schema_revision
        and manifest.data_as_of == header.data_as_of
        and len(manifest.objects) == header.objects
        and {item.part for item in manifest.objects} <= set(header.parts)
    )
    if not same:
        raise RefusedError(f"{HEADER} and the manifest of the set do not belong together")
    return manifest


def stored_files(
    folder: Path, header: Header, manifest: Manifest, cipher: Cipher
) -> Iterator[tuple[StoredFile, bytes]]:
    """Every stored file with its bytes, each compared with its checksum in the manifest."""
    expected = {(item.part, item.key): item for item in manifest.objects}
    for part in header.parts:
        with cipher.decrypt(folder / part) as stream:
            with tarfile.open(fileobj=stream, mode="r|") as archive:
                for member in archive:
                    item = expected.pop((part, member.name), None)
                    content = archive.extractfile(member)
                    if item is None or content is None:
                        raise BackupError(f"{part} holds a file the manifest does not name")
                    data = content.read()
                    if hashlib.sha256(data).hexdigest() != item.sha256:
                        raise BackupError(f"a stored file in {part} does not match its checksum")
                    yield item, data
            # The archive ends before its padding does.
            while stream.read(1024 * 1024):
                pass
    if expected:
        raise BackupError(f"{len(expected)} files of the manifest are not in the set")


@contextmanager
def part_writer(cipher: Cipher, target: Path, written: Written) -> Iterator[tarfile.TarFile]:
    with (
        cipher.encrypt(target, written) as stream,
        tarfile.open(fileobj=stream, mode="w|", format=tarfile.PAX_FORMAT) as archive,
    ):
        yield archive


# ------------------------------------------------------------------------- the backup folder
@dataclass(frozen=True, slots=True)
class FoundSet:
    path: Path
    header: Header
    digest: str
    verified: Mapping[str, Any] | None

    @property
    def facts(self) -> SetFacts:
        return SetFacts(
            self.header.set_id,
            self.header.created,
            complete=self.header.problems == 0,
            verified=self.verified is not None,
        )


def find_sets(directory: Path) -> tuple[list[FoundSet], list[str]]:
    """The sets of the folder, oldest first, and the names of folders that look like a set and
    cannot be read. Those are left alone: they may be somebody's last hope."""
    found: list[FoundSet] = []
    unreadable: list[str] = []
    for path in sorted(directory.iterdir()):
        if not path.is_dir() or not _SET_ID.fullmatch(path.name):
            continue
        try:
            header, digest = read_header(path)
            if header.set_id != path.name:
                raise RefusedError("the folder was renamed")
        except RefusedError:
            unreadable.append(path.name)
            continue
        found.append(FoundSet(path, header, digest, read_verified(path, digest)))
    return found, unreadable


def pick_set(directory: Path, name: str) -> FoundSet:
    """The set called ``name``; ``latest`` is the newest complete one."""
    found, _ = find_sets(directory)
    if name == "latest":
        complete = [item for item in found if item.header.problems == 0]
        if not complete:
            raise RefusedError(f"{directory} holds no complete set")
        return complete[-1]
    for item in found:
        if item.header.set_id == name:
            return item
    raise RefusedError(f"{directory} holds no readable set {name!r}; see `list`")


def read_verified(folder: Path, digest: str) -> Mapping[str, Any] | None:
    try:
        value = json.loads((folder / VERIFIED).read_bytes())
    except OSError, ValueError:
        return None
    # It counts only for the set as it was when it was checked.
    if not isinstance(value, dict) or value.get("digest") != digest:
        return None
    return value


def mark_verified(folder: Path, digest: str, how: str, now: datetime) -> Mapping[str, Any]:
    value = {"digest": digest, "verified_at": now.isoformat(), "how": how}
    write_durably(folder / VERIFIED, (json.dumps(value, indent=2) + "\n").encode())
    return value


def leftovers(directory: Path, older_than: timedelta) -> Sequence[Path]:
    """Folders of runs that were killed. A young one may still be in use."""
    limit = datetime.now(UTC) - older_than
    return [
        path
        for path in directory.iterdir()
        if path.is_dir()
        and path.name.startswith(PARTIAL)
        and datetime.fromtimestamp(path.stat().st_mtime, UTC) < limit
    ]
