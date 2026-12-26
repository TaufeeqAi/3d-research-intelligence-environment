"""The archive file of an export (docs/architecture/data-lifecycle.md, "Export format").

A ZIP that other software can read without this application:

    manifest.json          what is inside: format version, counts, SHA-256 of every file
    README.txt             the same in plain words
    records/<type>.jsonl   one JSON object per line and record
    records/people.jsonl   identifiers and display names of the people the records name
    files/<title>-<id>.pdf the original files, byte for byte

Everything is written as it is read: rows page by page and files in blocks, so the size of an
export does not change how much memory it takes. The manifest comes last, because only then the
checksums are known.
"""

import hashlib
import json
import re
import unicodedata
import zipfile
from collections.abc import Callable, Iterable, Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import IO, Any, BinaryIO, Self
from uuid import UUID

from app import __version__
from app.application.lifecycle.ports import ExportReader
from app.domain.common.errors import NotFoundError
from app.domain.lifecycle.models import DataExport, ExportedFile

FORMAT = "research-intelligence-export"
FORMAT_VERSION = "1.0"
_BLOCK = 1024 * 1024
# Columns that name a person. Their display names go into people.jsonl.
_PERSON_COLUMNS = ("created_by", "reviewer_id", "decided_by")

_README = """\
This archive holds {what} of Research Intelligence, exported on {when}.

manifest.json          what is inside: the format version, how many records of each type, and
                       the SHA-256 checksum of every file, so you can check that nothing changed
records/<type>.jsonl   the records, one JSON object per line (UTF-8)
records/people.jsonl   the display names of the people named in the records
files/                 the original PDF files; document_assets.jsonl says which record each
                       belongs to (the identifier at the end of the file name)

Records refer to each other by identifier. An identifier can name a record that is not in this
archive, for example a paper of the workspace that is not part of the exported project.

Not included: sign-in names and e-mail addresses, provider keys and settings, the audit trail,
and search indexes and graphs, which are computed from the records.
"""


@dataclass(slots=True)
class ArchiveReport:
    counts: dict[str, int] = field(default_factory=dict)
    # Files whose bytes were not in the store, or no longer had their recorded checksum.
    missing: list[dict[str, str]] = field(default_factory=list)
    entries: dict[str, dict[str, Any]] = field(default_factory=dict)


def _plain(value: Any) -> str:
    if isinstance(value, datetime):
        return value.astimezone(UTC).isoformat()
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, (UUID, Decimal)):
        # A number that was reported as 94.10 stays 94.10.
        return str(value)
    raise TypeError(f"a value of type {type(value).__name__} cannot be exported")


def to_json_line(record: Mapping[str, Any]) -> bytes:
    text = json.dumps(record, default=_plain, ensure_ascii=False, separators=(",", ":"))
    return text.encode() + b"\n"


def file_name(file: ExportedFile) -> str:
    """A readable name that is safe on every system. The title comes from a document, so only
    letters, digits and hyphens of it are used; the identifier makes the name unique."""
    ascii_title = unicodedata.normalize("NFKD", file.title).encode("ascii", "ignore").decode()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_title.lower()).strip("-")[:60].strip("-")
    return f"files/{slug or 'paper'}-{file.asset_id}.pdf"


class _Entry:
    """A file of the archive that is hashed and measured while it is written."""

    def __init__(self, target: IO[bytes]) -> None:
        self._target = target
        self._hash = hashlib.sha256()
        self.size = 0

    def write(self, data: bytes) -> None:
        self._target.write(data)
        self._hash.update(data)
        self.size += len(data)

    @property
    def sha256(self) -> str:
        return self._hash.hexdigest()


class ArchiveWriter:
    """Writes one archive. Records first, inside the database's consistent view; then the files,
    after it was closed, because copying them can take long; then what describes them all.

    ``progress`` is called all along and may raise to stop.
    """

    def __init__(
        self, path: Path, export: DataExport, *, now: datetime, progress: Callable[[], None]
    ) -> None:
        self._target = zipfile.ZipFile(path, "w", allowZip64=True)
        self._export = export
        self._now = now.astimezone(UTC)
        self._progress = progress
        self._report = ArchiveReport()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self._target.close()

    @contextmanager
    def _entry(self, name: str, *, compressed: bool = True) -> Iterator[_Entry]:
        info = zipfile.ZipInfo(name, date_time=self._now.timetuple()[:6])
        # A PDF is compressed already.
        info.compress_type = zipfile.ZIP_DEFLATED if compressed else zipfile.ZIP_STORED
        with self._target.open(info, "w", force_zip64=True) as raw:
            entry = _Entry(raw)
            yield entry
        self._report.entries[name] = {"sha256": entry.sha256, "size_bytes": entry.size}

    def add_records(self, reader: ExportReader) -> None:
        people: set[UUID] = set()
        for name, rows in reader.records():
            with self._entry(f"records/{name}.jsonl") as entry:
                count = 0
                for row in rows:
                    entry.write(to_json_line(row))
                    people.update(row[c] for c in _PERSON_COLUMNS if row.get(c) is not None)
                    count += 1
                    if count % 500 == 0:
                        self._progress()
            self._report.counts[name] = count
            self._progress()
        with self._entry("records/people.jsonl") as entry:
            count = 0
            for row in reader.people(people):
                entry.write(to_json_line(row))
                count += 1
        self._report.counts["people"] = count

    def add_files(
        self,
        files: Iterable[ExportedFile],
        open_object: Callable[[str], AbstractContextManager[BinaryIO]],
    ) -> None:
        """Copy the original files. One that is missing or damaged does not stop the export: it
        is named in the manifest and counted, and whoever sees the export sees the number."""
        copied = 0
        for file in files:
            try:
                with (
                    open_object(file.storage_key) as stream,
                    self._entry(file_name(file), compressed=False) as entry,
                ):
                    while block := stream.read(_BLOCK):
                        entry.write(block)
                        self._progress()
            except NotFoundError:
                self._missing(file, "not in the store")
                continue
            copied += 1
            if entry.sha256 != file.sha256:
                self._missing(file, "the stored bytes were changed")
        self._report.counts["files"] = copied

    def _missing(self, file: ExportedFile, problem: str) -> None:
        self._report.missing.append({"asset_id": str(file.asset_id), "problem": problem})

    def finish(self) -> ArchiveReport:
        export, report = self._export, self._report
        what = "one project" if export.project_id is not None else "one workspace"
        with self._entry("README.txt") as entry:
            entry.write(_README.format(what=what, when=self._now.date().isoformat()).encode())
        manifest = {
            "format": FORMAT,
            "schema_version": FORMAT_VERSION,
            "application_version": __version__,
            "exported_at": self._now.isoformat(),
            "scope": {
                "kind": export.target.kind.value,
                "workspace_id": str(export.workspace_id),
                "project_id": str(export.project_id) if export.project_id else None,
            },
            "counts": report.counts,
            "files": dict(report.entries),
            "missing_files": report.missing,
        }
        with self._entry("manifest.json") as entry:
            entry.write(json.dumps(manifest, indent=2, ensure_ascii=False).encode())
        return report
