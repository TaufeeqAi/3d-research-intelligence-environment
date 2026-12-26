"""Make one set.

The order is what makes a set consistent without stopping the application. The application writes a
file before the record that refers to it. So the database is read first, at one moment (a snapshot
shared by the dump and the counts), and the files after it:

* a file written while the backup runs is copied too, or not; no record of the set refers to it;
* a file deleted while the backup runs can be missing although a record of the set refers to it.
  The live database is then asked whether the record is gone as well, for a while, because a
  deletion that is running may remove the file first. If the record goes, the file was deleted on
  purpose: it is noted, and the deletion has to be applied again after a restore. If the record
  stays, the file is *lost*, and the set says so.
"""

import hashlib
import io
import secrets
import shutil
import tarfile
import time
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import psycopg

from app.core.config import Settings
from research_backup import database
from research_backup.config import BackupSettings
from research_backup.crypto import Cipher, Written
from research_backup.database import Server
from research_backup.errors import BackupError, IncompleteError
from research_backup.objects import ObjectStore
from research_backup.retention import sets_to_remove
from research_backup.sets import (
    DUMP,
    MANIFEST,
    MEDIA_TYPE,
    PARTIAL,
    FoundSet,
    Header,
    Manifest,
    SetFile,
    StoredFile,
    check_files,
    find_sets,
    leftovers,
    part_name,
    part_writer,
    write_header,
)
from research_backup.status import record_attempt, refresh

# A run that is still writing is younger than this.
ABANDONED_AFTER = timedelta(hours=24)
RECHECK_PAUSE_SECONDS = 10.0

# Every place the database refers to a stored file. ``sha256`` is null where none is recorded.
# A version registered by its checksum alone has an asset and no file: it was never uploaded, so
# it has no ingestion job and no stored parse.
REFERENCES = """
SELECT 'document_assets' AS source, a.id::text AS id, a.storage_key AS key, a.sha256 AS sha256,
       EXISTS (SELECT 1 FROM public.ingestion_jobs j WHERE j.asset_id = a.id)
       OR EXISTS (SELECT 1 FROM public.parse_runs p
                  WHERE p.asset_id = a.id AND p.output_storage_key IS NOT NULL) AS uploaded
FROM public.document_assets a
UNION ALL
SELECT 'parse_runs', id::text, output_storage_key, output_hash, true
FROM public.parse_runs WHERE output_storage_key IS NOT NULL
UNION ALL
SELECT 'extraction_runs', id::text, output_storage_key, NULL, true
FROM public.extraction_runs WHERE output_storage_key IS NOT NULL
UNION ALL
SELECT 'ingestion_jobs', j.id::text, o.value, NULL, true
FROM public.ingestion_jobs j, jsonb_each_text(j.stage_outputs) o
WHERE o.value LIKE 'tenants/%'
"""


@dataclass(frozen=True, slots=True)
class Reference:
    source: str
    id: str
    key: str
    sha256: str | None


def references(connection: psycopg.Connection[tuple[Any, ...]]) -> Iterator[tuple[Reference, bool]]:
    """Every reference, and whether its file must exist."""
    with connection.cursor() as cursor:
        cursor.execute(REFERENCES.encode())
        for source, id_, key, sha256, uploaded in cursor:
            yield Reference(source, id_, key, sha256), bool(uploaded)


@dataclass(slots=True)
class Timings:
    seconds: dict[str, float] = field(default_factory=dict)

    def add(self, name: str, since: datetime) -> datetime:
        now = datetime.now(UTC)
        self.seconds[name] = round((now - since).total_seconds(), 2)
        return now


@dataclass(frozen=True, slots=True)
class Created:
    found: FoundSet
    problems: tuple[dict[str, Any], ...]
    deleted_meanwhile: int
    seconds: dict[str, float]


def create(
    backup: BackupSettings, settings: Settings, objects: ObjectStore, cipher: Cipher
) -> Created:
    """Make a set and record the outcome in the status file, also when it fails."""
    directory = backup.directory
    started = datetime.now(UTC)
    try:
        created = _create(backup, settings, objects, cipher, directory, started)
    except Exception as error:
        record_attempt(
            directory,
            started_at=started,
            finished_at=datetime.now(UTC),
            # The status file is read by monitoring; details belong to the log of the run.
            error=str(error) if isinstance(error, BackupError) else type(error).__name__,
        )
        raise
    problem = (
        f"{len(created.problems)} stored files are missing or damaged; the set was kept, and is "
        "marked incomplete"
        if created.problems
        else None
    )
    record_attempt(
        directory,
        started_at=started,
        finished_at=datetime.now(UTC),
        error=problem,
        created=created.found,
    )
    return created


def _create(
    backup: BackupSettings,
    settings: Settings,
    objects: ObjectStore,
    cipher: Cipher,
    directory: Path,
    started: datetime,
) -> Created:
    set_id = f"{started:%Y%m%dT%H%M%SZ}-{secrets.token_hex(3)}"
    folder = directory / f"{PARTIAL}{set_id}"
    folder.mkdir(mode=0o700)
    try:
        header, manifest, timings = _write(
            backup, settings, objects, cipher, folder, set_id, started
        )
        digest = write_header(folder, header)
        since = datetime.now(UTC)
        # What is on the disk is what was sent to it. Needs no key.
        check_files(folder, header)
        timings.add("read back", since)
        final = directory / set_id
        folder.replace(final)
    except BaseException:
        shutil.rmtree(folder, ignore_errors=True)
        raise
    return Created(
        FoundSet(final, header, digest, None),
        manifest.problems,
        len(manifest.deleted_meanwhile),
        timings.seconds,
    )


def _write(
    backup: BackupSettings,
    settings: Settings,
    objects: ObjectStore,
    cipher: Cipher,
    folder: Path,
    set_id: str,
    started: datetime,
) -> tuple[Header, Manifest, Timings]:
    server = Server.from_url(settings.effective_migration_database_url)
    timings = Timings()
    files: list[SetFile] = []
    since = started
    with database.snapshot(server) as taken:
        described = database.describe(taken)
        expected = list(references(taken.connection))
        communities = [
            str(row[0])
            for row in taken.connection.execute(
                "SELECT DISTINCT workspace_id FROM public.graphrag_indexes ORDER BY 1"
            )
        ]
        key_ids = [
            str(row[0])
            for row in taken.connection.execute(
                "SELECT DISTINCT master_key_id FROM public.provider_credentials "
                "WHERE master_key_id IS NOT NULL ORDER BY 1"
            )
        ]
        written = Written()
        with cipher.encrypt(folder / DUMP, written) as stream:
            database.dump(server, taken.id, stream)
        files.append(SetFile(DUMP, written.size, written.sha256))
        data_as_of, revision = taken.taken_at, taken.schema_revision
    since = timings.add("database", since)

    copied = _copy_objects(objects, cipher, folder, backup.part_bytes, files)
    timings.add("stored files", since)
    problems, deleted = _compare(server, expected, copied, backup.recheck_seconds)

    manifest = Manifest(
        set_id=set_id,
        data_as_of=data_as_of.isoformat(),
        schema_revision=revision,
        database=described,
        objects=tuple(copied.values()),
        problems=tuple(problems),
        deleted_meanwhile=tuple(deleted),
        community_workspaces=tuple(communities),
        credential_key_ids=tuple(key_ids),
    )
    written = Written()
    with cipher.encrypt(folder / MANIFEST, written) as stream:
        stream.write(manifest.encode())
    files.append(SetFile(MANIFEST, written.size, written.sha256))
    header = Header(
        set_id=set_id,
        created_at=started.isoformat(),
        data_as_of=data_as_of.isoformat(),
        schema_revision=revision,
        objects=len(copied),
        object_bytes=sum(item.size for item in copied.values()),
        problems=len(problems),
        files=tuple(sorted(files, key=lambda file: file.name)),
    )
    return header, manifest, timings


def _copy_objects(
    objects: ObjectStore, cipher: Cipher, folder: Path, part_bytes: int, files: list[SetFile]
) -> dict[str, StoredFile]:
    """Every stored file, in encrypted parts. A file that vanishes between listing and reading is
    left out here and judged in :func:`_compare`."""
    copied: dict[str, StoredFile] = {}
    keys = iter(objects.keys())
    pending = next(keys, None)
    number = 0
    while pending is not None:
        name, written, size = part_name(number), Written(), 0
        with part_writer(cipher, folder / name, written) as archive:
            while pending is not None and size < part_bytes:
                found = objects.read(pending)
                if found is not None:
                    data, media_type = found
                    member = tarfile.TarInfo(pending)
                    member.size = len(data)
                    member.pax_headers = {MEDIA_TYPE: media_type}
                    archive.addfile(member, io.BytesIO(data))
                    copied[pending] = StoredFile(
                        pending, hashlib.sha256(data).hexdigest(), len(data), media_type, name
                    )
                    size += len(data)
                pending = next(keys, None)
        files.append(SetFile(name, written.size, written.sha256))
        number += 1
    return copied


def _compare(
    server: Server,
    expected: list[tuple[Reference, bool]],
    copied: dict[str, StoredFile],
    recheck_seconds: int,
) -> tuple[list[dict[str, Any]], list[str]]:
    """References whose file is missing or wrong, and files deleted together with their record."""
    problems: list[dict[str, Any]] = []
    missing: list[Reference] = []
    for reference, uploaded in expected:
        item = copied.get(reference.key)
        if item is None:
            if uploaded:
                missing.append(reference)
        elif reference.sha256 is not None and item.sha256 != reference.sha256:
            problems.append(_problem(reference, "does not match its recorded checksum"))
    deleted: set[str] = set()
    until = time.monotonic() + recheck_seconds
    while missing:
        with server.connect() as connection:
            still_there = {reference for reference, _ in references(connection)}
        deleted |= {reference.key for reference in missing if reference not in still_there}
        missing = [reference for reference in missing if reference in still_there]
        if not missing or time.monotonic() >= until:
            break
        time.sleep(min(RECHECK_PAUSE_SECONDS, max(0.0, until - time.monotonic())))
    problems += [_problem(reference, "is missing from the object store") for reference in missing]
    return problems, sorted(deleted)


def _problem(reference: Reference, what: str) -> dict[str, Any]:
    return {"record": reference.source, "id": reference.id, "key": reference.key, "file": what}


def raise_for_problems(created: Created) -> None:
    if created.problems:
        raise IncompleteError(
            f"set {created.found.header.set_id} was written, but {len(created.problems)} stored "
            "files that the database refers to are missing or damaged:\n"
            + "\n".join(
                f"  {item['record']} {item['id']}: the file {item['file']}"
                for item in created.problems[:20]
            )
        )


# --------------------------------------------------------------------------------- pruning
def prune(backup: BackupSettings, *, dry_run: bool = False) -> list[str]:
    """Remove the sets no rule keeps, and what killed runs left behind. Returns the names."""
    directory = backup.directory
    found, _ = find_sets(directory)
    paths = {item.header.set_id: item.path for item in found}
    removable = sets_to_remove((item.facts for item in found), backup.retention)
    targets = [paths[item.set_id] for item in removable]
    targets += leftovers(directory, ABANDONED_AFTER)
    if dry_run:
        return [path.name for path in targets]
    for path in targets:
        # Out of sight first: a set that is half removed must not look like a set.
        doomed = path
        if not path.name.startswith(PARTIAL):
            doomed = path.with_name(f"{PARTIAL}{path.name}")
            path.replace(doomed)
        shutil.rmtree(doomed)
    if targets:
        refresh(directory)
    return [path.name for path in targets]
