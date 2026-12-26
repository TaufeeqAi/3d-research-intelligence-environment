"""The backup tool without a database: what a set looks like, what is refused, what is removed.

The real programs (pg_dump, age) and a real loss are the restore drill's part
(infrastructure/backup/drill.py). Encryption is replaced here by a cipher that is good enough to
notice a wrong key and a cut file.
"""

import hashlib
import json
import shutil
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path
from typing import IO, Any

import pytest
from pydantic import ValidationError
from research_backup import create as creation
from research_backup.config import BackupSettings
from research_backup.create import REFERENCES, Reference, prune
from research_backup.crypto import Age, Written, hash_file
from research_backup.database import DERIVED_TABLES, Server, differences
from research_backup.errors import BackupError, RefusedError
from research_backup.objects import FolderObjects
from research_backup.restore import WRITERS, Restore, Target
from research_backup.retention import Retention, SetFacts, sets_to_remove
from research_backup.sets import (
    DUMP,
    HEADER,
    MANIFEST,
    PARTIAL,
    FoundSet,
    Header,
    Manifest,
    SetFile,
    check_files,
    find_sets,
    mark_verified,
    pick_set,
    read_header,
    read_manifest,
    stored_files,
    write_header,
)
from research_backup.status import read_status, record_attempt, refresh

from app.core.config import Settings
from app.infrastructure.postgres.tables import metadata

NOW = datetime(2026, 12, 24, 3, 0, tzinfo=UTC)
RECIPIENT = "age1" + "q" * 58


# ------------------------------------------------------------------------------ helpers
class FakeCipher:
    """Turns every bit over and adds a tag that depends on the key."""

    def __init__(self, key: bytes = b"right") -> None:
        self._key = key

    def _tag(self, data: bytes) -> bytes:
        return hashlib.sha256(self._key + data).digest()

    @contextmanager
    def encrypt(self, target: Path, written: Written) -> Iterator[IO[bytes]]:
        buffer = _KeptOpen()
        yield buffer
        data = bytes(255 - byte for byte in buffer.getvalue())
        target.write_bytes(data + self._tag(data))
        found = hash_file(target)
        written.size, written.sha256 = found.size, found.sha256

    @contextmanager
    def decrypt(self, source: Path) -> Iterator[IO[bytes]]:
        content = source.read_bytes()
        data, tag = content[:-32], content[-32:]
        if tag != self._tag(data):
            raise BackupError(f"{source.name} cannot be decrypted: no identity matched")
        yield BytesIO(bytes(255 - byte for byte in data))


class _KeptOpen(BytesIO):
    def close(self) -> None:
        """A tar stream closes what it writes to; the content is still needed."""


def _objects(root: Path, files: dict[str, bytes]) -> FolderObjects:
    store = FolderObjects(root)
    for key, data in files.items():
        store.write(key, data, "application/pdf")
    return store


def _make_set(
    directory: Path,
    created_at: datetime,
    files: dict[str, bytes] | None = None,
    *,
    problems: int = 0,
    part_bytes: int = 1000,
) -> FoundSet:
    """A complete set as ``create`` lays it out, with an empty dump."""
    set_id = f"{created_at:%Y%m%dT%H%M%SZ}-{created_at:%d%H%M}"
    folder = directory / set_id
    folder.mkdir()
    cipher = FakeCipher()
    listed: list[SetFile] = []
    store = _objects(directory.parent / f"objects-{set_id}", files or {})
    copied = creation._copy_objects(store, cipher, folder, part_bytes, listed)
    manifest = Manifest(
        set_id=set_id,
        data_as_of=created_at.isoformat(),
        schema_revision="0012",
        database={},
        objects=tuple(copied.values()),
    )
    for name, content in ((DUMP, b"dump"), (MANIFEST, manifest.encode())):
        written = Written()
        with cipher.encrypt(folder / name, written) as stream:
            stream.write(content)
        listed.append(SetFile(name, written.size, written.sha256))
    header = Header(
        set_id=set_id,
        created_at=created_at.isoformat(),
        data_as_of=created_at.isoformat(),
        schema_revision="0012",
        objects=len(copied),
        object_bytes=sum(item.size for item in copied.values()),
        problems=problems,
        files=tuple(listed),
    )
    return FoundSet(folder, header, write_header(folder, header), None)


@pytest.fixture
def directory(tmp_path: Path) -> Path:
    folder = tmp_path / "sets"
    folder.mkdir()
    return folder


def _settings(directory: Path | None = None, **values: Any) -> BackupSettings:
    return BackupSettings(_env_file=None, dir=directory, **values)


# ---------------------------------------------------------------------------- the settings
def test_a_backup_without_a_public_key_is_refused() -> None:
    with pytest.raises(RefusedError, match="would not be encrypted"):
        _ = _settings().recipient_keys


def test_a_private_key_in_the_place_of_the_public_one_is_refused_and_not_repeated() -> None:
    secret = "AGE-SECRET-KEY-1" + "Q" * 40
    with pytest.raises(ValidationError) as refused:
        _settings(recipients=secret)
    message = refused.value.errors()[0]["msg"]
    assert "private key" in message
    assert secret not in message


def test_a_backup_folder_that_is_not_there_is_not_created(tmp_path: Path) -> None:
    """An unmounted disk would otherwise be replaced by a folder on the disk it protects."""
    missing = tmp_path / "not-mounted"
    with pytest.raises(RefusedError, match="mounted"):
        _ = _settings(missing).directory
    assert not missing.exists()


# -------------------------------------------------------------------------- reading a set
def test_a_set_gives_back_every_file_it_was_given(directory: Path) -> None:
    files = {f"tenants/{number:036d}/a.pdf": bytes([number]) * 400 for number in range(7)}
    found = _make_set(directory, NOW, files)
    assert len(found.header.parts) == 3  # 1000 bytes to a part: 3 + 3 + 1 files
    check_files(found.path, found.header)
    manifest = read_manifest(found.path, found.header, FakeCipher())
    restored = {
        item.key: data
        for item, data in stored_files(found.path, found.header, manifest, FakeCipher())
    }
    assert restored == files


@pytest.mark.parametrize("name", [DUMP, MANIFEST, "objects-00000.tar.age"])
def test_a_changed_byte_anywhere_is_found_without_the_key(directory: Path, name: str) -> None:
    found = _make_set(directory, NOW, {"tenants/a/file": b"content"})
    path = found.path / name
    data = bytearray(path.read_bytes())
    data[len(data) // 2] ^= 1
    path.write_bytes(bytes(data))
    with pytest.raises(RefusedError, match=f"{name} does not have its recorded checksum"):
        check_files(found.path, found.header)


def test_a_missing_file_is_found_without_the_key(directory: Path) -> None:
    found = _make_set(directory, NOW, {"tenants/a/file": b"content"})
    (found.path / "objects-00000.tar.age").unlink()
    with pytest.raises(RefusedError, match=r"objects-00000\.tar\.age is missing"):
        check_files(found.path, found.header)


def test_the_wrong_key_is_refused(directory: Path) -> None:
    found = _make_set(directory, NOW)
    with pytest.raises(RefusedError, match="cannot be decrypted"):
        read_manifest(found.path, found.header, FakeCipher(b"wrong"))


def test_the_files_of_two_sets_cannot_be_mixed(directory: Path) -> None:
    """Every file on its own is authentic: they were encrypted with the right key."""
    first = _make_set(directory, NOW, {"tenants/a/file": b"content"})
    second = _make_set(directory, NOW + timedelta(days=1), {"tenants/a/file": b"content"})
    shutil.copy(first.path / MANIFEST, second.path / MANIFEST)
    with pytest.raises(RefusedError, match="do not belong together"):
        read_manifest(second.path, second.header, FakeCipher())


def test_a_part_with_a_file_the_manifest_does_not_name_is_refused(directory: Path) -> None:
    first = _make_set(directory, NOW, {"tenants/a/file": b"content"})
    second = _make_set(directory, NOW + timedelta(days=1), {"tenants/b/other": b"content"})
    manifest = read_manifest(second.path, second.header, FakeCipher())
    shutil.copy(first.path / "objects-00000.tar.age", second.path / "objects-00000.tar.age")
    with pytest.raises(BackupError, match="does not name"):
        list(stored_files(second.path, second.header, manifest, FakeCipher()))


@pytest.mark.parametrize("name", ["../../secrets", "/etc/passwd", "objects-1.tar.age", "x"])
def test_a_header_cannot_point_outside_its_folder(directory: Path, name: str) -> None:
    found = _make_set(directory, NOW)
    value = json.loads((found.path / HEADER).read_text(encoding="utf-8"))
    value["files"].append({"name": name, "size": 1, "sha256": "0" * 64})
    (found.path / HEADER).write_text(json.dumps(value), encoding="utf-8")
    with pytest.raises(RefusedError, match="does not describe a set"):
        read_header(found.path)


def test_a_newer_format_is_refused_by_name(directory: Path) -> None:
    found = _make_set(directory, NOW)
    value = json.loads((found.path / HEADER).read_text(encoding="utf-8"))
    (found.path / HEADER).write_text(json.dumps({**value, "format": 2}), encoding="utf-8")
    with pytest.raises(RefusedError, match="format 2"):
        read_header(found.path)


def test_a_stored_file_cannot_be_written_outside_the_storage_folder(tmp_path: Path) -> None:
    store = FolderObjects(tmp_path / "objects")
    with pytest.raises(RefusedError):
        store.write("../outside", b"", "text/plain")


def test_the_latest_set_is_the_newest_complete_one(directory: Path) -> None:
    good = _make_set(directory, NOW)
    _make_set(directory, NOW + timedelta(days=1), problems=2)
    assert pick_set(directory, "latest").header.set_id == good.header.set_id
    with pytest.raises(RefusedError, match="no readable set"):
        pick_set(directory, "../elsewhere")


# ---------------------------------------------------------------------- what is kept
def _facts(day: datetime, *, complete: bool = True, verified: bool = False) -> SetFacts:
    return SetFacts(f"{day:%Y%m%d}", day, complete, verified)


def test_the_newest_set_of_each_day_week_and_month_is_kept() -> None:
    sets = [_facts(NOW - timedelta(days=age)) for age in range(200)]
    removed = {item.set_id for item in sets_to_remove(sets, Retention(7, 4, 6))}
    kept = [item.created_at.date().isoformat() for item in sets if item.set_id not in removed]
    assert kept == [
        *(f"2026-12-{day}" for day in range(24, 17, -1)),
        # 20 December is a Sunday, so it stands for its week and is among the seven days.
        "2026-12-13",
        "2026-12-06",
        *("2026-11-30", "2026-10-31", "2026-09-30", "2026-08-31", "2026-07-31"),
    ]


def test_the_newest_verified_set_is_never_removed() -> None:
    """Backups have been unreadable for a year and nobody noticed. The only good one is old."""
    good = _facts(NOW - timedelta(days=365), verified=True)
    older = _facts(NOW - timedelta(days=366), verified=True)
    later = [_facts(NOW - timedelta(days=age)) for age in range(300)]
    removed = sets_to_remove([good, older, *later], Retention(1, 0, 0))
    assert good not in removed
    assert older in removed
    assert len(removed) == 300


def test_an_incomplete_set_does_not_push_out_a_complete_one() -> None:
    morning = _facts(NOW)
    evening = SetFacts("evening", NOW + timedelta(hours=12), complete=False, verified=False)
    assert sets_to_remove([morning, evening], Retention(1, 0, 0)) == []
    # Neither does a row of them: the last complete set stays however old it gets.
    broken = [_facts(NOW + timedelta(days=day), complete=False) for day in range(1, 9)]
    assert morning not in sets_to_remove([morning, *broken], Retention(3, 0, 0))


def test_no_setting_removes_the_last_set() -> None:
    only = _facts(NOW)
    assert sets_to_remove([only], Retention(0, 0, 0)) == []


def test_pruning_removes_folders_and_leaves_what_it_cannot_read(directory: Path) -> None:
    sets = [_make_set(directory, NOW - timedelta(days=age)) for age in range(5)]
    mark_verified(sets[3].path, sets[3].digest, "check", NOW)
    (sets[4].path / HEADER).write_text("{}", encoding="utf-8")
    fresh = directory / f"{PARTIAL}running"
    fresh.mkdir()
    backup = _settings(directory, keep_daily=1, keep_weekly=0, keep_monthly=0)

    expected = [sets[2].path.name, sets[1].path.name]
    assert prune(backup, dry_run=True) == expected
    assert all(item.path.is_dir() for item in sets)
    assert prune(backup) == expected
    left = {path.name for path in directory.iterdir() if path.is_dir()}
    assert left == {sets[0].path.name, sets[3].path.name, sets[4].path.name, fresh.name}
    assert read_status(directory)["sets"] == {
        "readable": 2,
        "unreadable": 1,
        "oldest": sets[3].path.name,
        "newest": sets[0].path.name,
    }


def test_a_set_that_changed_after_it_was_verified_is_not_verified(directory: Path) -> None:
    found = _make_set(directory, NOW)
    mark_verified(found.path, found.digest, "restore", NOW)
    assert find_sets(directory)[0][0].verified is not None
    header = (found.path / HEADER).read_bytes()
    (found.path / HEADER).write_bytes(header.replace(b'"problems": 0', b'"problems":  0'))
    assert find_sets(directory)[0][0].verified is None


# -------------------------------------------------------------------------- the status file
def test_the_status_file_holds_what_the_monitoring_reads(directory: Path) -> None:
    """The agreement with the metrics of the API: three keys, and a time with a zone. Without a
    good backup they are absent, which the alert reports as a file it cannot use."""

    def agreed() -> dict[str, Any]:
        status = read_status(directory)
        return {
            key: status[key] for key in ("last_success_at", "set_id", "verified") if key in status
        }

    record_attempt(directory, started_at=NOW, finished_at=NOW, error="the disk is full")
    assert agreed() == {}

    good = _make_set(directory, NOW)
    record_attempt(directory, started_at=NOW, finished_at=NOW, error=None, created=good)
    expected = {
        "last_success_at": NOW.isoformat(),
        "set_id": good.header.set_id,
        "verified": False,
    }
    assert agreed() == expected
    assert datetime.fromisoformat(agreed()["last_success_at"]).tzinfo is not None

    later = NOW + timedelta(days=1)
    record_attempt(directory, started_at=later, finished_at=later, error="the disk is full")
    assert agreed() == expected
    mark_verified(good.path, good.digest, "check", later)
    refresh(directory)
    assert agreed() == {**expected, "verified": True}


def test_a_failed_run_does_not_hide_the_last_good_set(directory: Path) -> None:
    good = _make_set(directory, NOW)
    record_attempt(directory, started_at=NOW, finished_at=NOW, error=None, created=good)
    later = NOW + timedelta(days=1)
    record_attempt(directory, started_at=later, finished_at=later, error="the disk is full")
    status = read_status(directory)
    assert status["last_attempt"]["ok"] is False
    assert status["last_attempt"]["error"] == "the disk is full"
    assert status["last_success"]["set_id"] == good.header.set_id
    assert status["last_success"]["finished_at"] == NOW.isoformat()
    assert (status["last_success"]["verified"], status["last_verified"]) == (False, None)

    mark_verified(good.path, good.digest, "restore", later)
    record_attempt(directory, started_at=later, finished_at=later, error="again")
    status = read_status(directory)
    assert status["last_success"]["verified"] is True
    assert status["last_verified"] == {
        "set_id": good.header.set_id,
        "verified_at": later.isoformat(),
        "how": "restore",
    }


# ------------------------------------------------------------- files and the records' view
class _Database:
    """Answers with the records that are left, one list for each time it is asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *answers: list[Reference]) -> None:
        self.answers = list(answers)
        self.server = Server("", None, "owner", "research")
        monkeypatch.setattr(Server, "connect", lambda _: _Nothing())
        monkeypatch.setattr(creation, "references", self._references)
        monkeypatch.setattr(creation, "RECHECK_PAUSE_SECONDS", 0.0)

    def _references(self, _: object) -> list[tuple[Reference, bool]]:
        answer = self.answers.pop(0) if len(self.answers) > 1 else self.answers[0]
        return [(reference, True) for reference in answer]


class _Nothing:
    def __enter__(self) -> None: ...
    def __exit__(self, *_: object) -> None: ...


def test_a_missing_file_is_lost_only_when_its_record_stays(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    lost = Reference("document_assets", "1", "tenants/a/lost", "a" * 64)
    going = Reference("document_assets", "2", "tenants/a/going", "b" * 64)
    # A deletion is running: its file is gone at once, its record at the second look.
    database = _Database(monkeypatch, [lost, going], [lost])
    expected = [(lost, True), (going, True)]
    problems, deleted = creation._compare(database.server, expected, {}, recheck_seconds=1)
    assert deleted == ["tenants/a/going"]
    assert [(item["id"], item["file"]) for item in problems] == [
        ("1", "is missing from the object store")
    ]


def test_a_version_known_by_its_checksum_alone_is_not_a_missing_file(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    known = Reference("document_assets", "1", "tenants/a/known", "a" * 64)
    database = _Database(monkeypatch, [known])
    assert creation._compare(database.server, [(known, False)], {}, recheck_seconds=0) == ([], [])


# ------------------------------------------------------------------------------ the schema
def test_nothing_refers_to_the_tables_that_are_left_out() -> None:
    """A row that refers to an excluded table could not be restored."""
    assert set(DERIVED_TABLES) <= set(metadata.tables)
    for table in metadata.tables.values():
        if table.name in DERIVED_TABLES:
            continue
        referred = {key.column.table.name for key in table.foreign_keys}
        assert not referred & set(DERIVED_TABLES), table.name


def test_every_column_that_names_a_stored_file_is_compared_with_the_store() -> None:
    columns = {
        (table.name, column.name)
        for table in metadata.tables.values()
        for column in table.columns
        if column.name.endswith("storage_key")
    }
    assert columns
    for table, column in columns:
        assert f"public.{table}" in REFERENCES
        assert column in REFERENCES


def test_a_lost_security_rule_is_named() -> None:
    before = {"policies": ["papers tenant_isolation"], "tables": ["papers row_security=true"]}
    after = {"policies": [], "tables": ["papers row_security=false"]}
    assert differences(before, after) == [
        "policies: missing: papers tenant_isolation",
        "tables: missing: papers row_security=true",
        "tables: unexpected: papers row_security=false",
    ]


def test_a_database_password_is_not_part_of_what_is_shown() -> None:
    server = Server.from_url(
        "postgresql+psycopg://owner:hidden%40word@db:5433/research?sslmode=require"
    )
    assert "hidden" not in server.conninfo
    assert server.environment()["PGPASSWORD"] == "hidden@word"
    assert "sslmode=require" in server.conninfo


# -------------------------------------------------------------- the files of a restore
def _restore_files(found: FoundSet, store: FolderObjects, *, occupied: bool) -> dict[str, int]:
    restore = Restore(
        found, Settings(_env_file=None), store, FakeCipher(), Target(), lambda _: None
    )
    restore._write_objects(read_manifest(found.path, found.header, FakeCipher()), occupied)
    counts: dict[str, int] = restore.report.details["stored_files"]
    return counts


def _content(store: FolderObjects) -> dict[str, bytes]:
    content: dict[str, bytes] = {}
    for key in list(store.keys()):
        found = store.read(key)
        assert found is not None
        content[key] = found[0]
    return content


def test_a_restore_writes_every_file_once_however_many_there_are(
    directory: Path, tmp_path: Path
) -> None:
    files = {f"tenants/t/{number}": bytes([number]) * 200 for number in range(WRITERS * 5 + 3)}
    found = _make_set(directory, NOW, files)
    store = FolderObjects(tmp_path / "restored")
    assert _restore_files(found, store, occupied=False)["written"] == len(files)
    assert _content(store) == files


def test_a_merge_keeps_what_is_intact_or_newer_and_replaces_what_is_damaged(
    directory: Path, tmp_path: Path
) -> None:
    found = _make_set(
        directory,
        NOW,
        {
            "tenants/t/lost": b"lost",
            "tenants/t/intact": b"intact",
            "tenants/t/damaged": b"damaged",
            "ledger/deletions": b"as it was at the backup",
        },
    )
    store = _objects(
        tmp_path / "surviving",
        {
            "tenants/t/intact": b"intact",
            "tenants/t/damaged": b"xxxxxxx",
            "tenants/t/uploaded-later": b"later",
            "ledger/deletions": b"with what was deleted since",
        },
    )
    assert _restore_files(found, store, occupied=True) == {
        "written": 1,
        "already_there": 1,
        "replaced_because_damaged": 1,
        "kept_because_newer": 1,
    }
    assert _content(store) == {
        "tenants/t/lost": b"lost",
        "tenants/t/intact": b"intact",
        "tenants/t/damaged": b"damaged",
        "tenants/t/uploaded-later": b"later",
        "ledger/deletions": b"with what was deleted since",
    }


def test_a_file_that_cannot_be_written_fails_the_restore(directory: Path, tmp_path: Path) -> None:
    class FullStore(FolderObjects):
        def write(self, key: str, data: bytes, media_type: str) -> None:
            if key.endswith("/7"):
                raise BackupError("the store is full")
            super().write(key, data, media_type)

    found = _make_set(directory, NOW, {f"tenants/t/{number}": b"x" for number in range(30)})
    with pytest.raises(BackupError, match="the store is full"):
        _restore_files(found, FullStore(tmp_path / "restored"), occupied=False)


# ------------------------------------------------------------------------ the real program
needs_age = pytest.mark.skipif(
    shutil.which("age") is None or shutil.which("age-keygen") is None,
    reason="age is not installed; the restore drill uses it in its container",
)


def _key(path: Path) -> str:
    subprocess.run(  # noqa: S603 - a path of the test
        ["age-keygen", "-o", str(path)],  # noqa: S607
        check=True,
        capture_output=True,
    )
    line = next(line for line in path.read_text().splitlines() if "public key" in line)
    return line.split(": ")[1]


@needs_age
def test_age_encrypts_for_every_recipient_and_refuses_other_keys(tmp_path: Path) -> None:
    first, second, other = (tmp_path / name for name in ("first", "second", "other"))
    recipients = (_key(first), _key(second))
    _key(other)
    data = b"evidence" * 100_000
    target, written = tmp_path / "file.age", Written()
    with Age(recipients=recipients).encrypt(target, written) as stream:
        stream.write(data)
    assert (written.size, written.sha256) == (hash_file(target).size, hash_file(target).sha256)
    assert b"evidence" not in target.read_bytes()
    for identity in (first, second):
        with Age(identity=identity).decrypt(target) as stream:
            assert stream.read() == data
    with (
        pytest.raises(BackupError, match="no identity matched"),
        Age(identity=other).decrypt(target) as stream,
    ):
        stream.read()


@needs_age
def test_age_notices_a_file_that_was_cut_short(tmp_path: Path) -> None:
    recipient = _key(tmp_path / "key")
    target = tmp_path / "file.age"
    with Age(recipients=(recipient,)).encrypt(target, Written()) as stream:
        stream.write(b"x" * 500_000)
    target.write_bytes(target.read_bytes()[:-70_000])
    with (
        pytest.raises(BackupError, match="cannot be decrypted"),
        Age(identity=tmp_path / "key").decrypt(target) as stream,
    ):
        shutil.copyfileobj(stream, BytesIO())


@needs_age
def test_a_full_backup_disk_ends_the_run_instead_of_hanging(tmp_path: Path) -> None:
    recipient = _key(tmp_path / "key")
    target = tmp_path / "is-a-folder"
    target.mkdir()
    with (
        pytest.raises(BackupError, match="could not write"),
        Age(recipients=(recipient,)).encrypt(target, Written()) as stream,
    ):
        stream.writelines(b"x" * 1_000_000 for _ in range(200))


def test_a_missing_program_is_named(tmp_path: Path) -> None:
    cipher = Age(recipients=(RECIPIENT,), program="no-such-program")
    with pytest.raises(BackupError, match="is not installed"), cipher.encrypt(tmp_path, Written()):
        pass
