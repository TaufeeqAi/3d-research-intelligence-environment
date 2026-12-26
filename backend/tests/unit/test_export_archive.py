"""The archive file of an export: its format is a promise to other software (ADR-031)."""

import hashlib
import io
import json
import zipfile
from collections.abc import Collection, Iterator, Mapping, Sequence
from contextlib import AbstractContextManager
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, BinaryIO, cast
from uuid import UUID, uuid4

import pytest

from app.application.lifecycle.archive import ArchiveReport, ArchiveWriter, file_name, to_json_line
from app.domain.common.errors import NotFoundError
from app.domain.lifecycle.models import DataExport, ExportedFile
from app.domain.vocabulary import ExportState

NOW = datetime(2026, 12, 24, 10, 30, tzinfo=UTC)
AUTHOR = uuid4()


def exported_file(title: str = "WorldSim", data: bytes = b"%PDF-1.7 one") -> ExportedFile:
    return ExportedFile(
        asset_id=uuid4(),
        paper_version_id=uuid4(),
        title=title,
        storage_key=f"key/{uuid4()}",
        sha256=hashlib.sha256(data).hexdigest(),
        byte_size=len(data),
    )


class Reader:
    """Records as a database would give them."""

    def __init__(self, records: Mapping[str, Sequence[Mapping[str, Any]]]) -> None:
        self._records = records

    def records(self) -> Iterator[tuple[str, Iterator[Mapping[str, Any]]]]:
        for name, rows in self._records.items():
            yield name, iter(rows)

    def people(self, user_ids: Collection[UUID]) -> Iterator[Mapping[str, Any]]:
        return iter([{"id": user, "display_name": "A. Researcher"} for user in sorted(user_ids)])

    def files(self) -> Sequence[ExportedFile]:
        return []


def write(
    path: Path,
    records: Mapping[str, Sequence[Mapping[str, Any]]],
    files: Mapping[ExportedFile, bytes | None] | None = None,
    project_id: UUID | None = None,
) -> ArchiveReport:
    contents = {file.storage_key: data for file, data in (files or {}).items()}

    def open_object(key: str) -> AbstractContextManager[BinaryIO]:
        data = contents[key]
        if data is None:
            raise NotFoundError("stored object", key)
        return cast(AbstractContextManager[BinaryIO], io.BytesIO(data))

    export = DataExport(
        id=uuid4(),
        tenant_id=uuid4(),
        workspace_id=uuid4(),
        project_id=project_id,
        state=ExportState.RUNNING,
        available_at=NOW,
        created_at=NOW,
        created_by=AUTHOR,
    )
    with ArchiveWriter(path, export, now=NOW, progress=lambda: None) as archive:
        archive.add_records(Reader(records))
        archive.add_files(list(files or {}), open_object)
        return archive.finish()


def test_the_manifest_has_the_checksum_and_size_of_every_other_file(tmp_path: Path) -> None:
    path = tmp_path / "export.zip"
    data = b"%PDF-1.7 " + b"x" * 3_000_000
    paper = exported_file(data=data)
    records = {"papers": [{"id": uuid4(), "title": "WorldSim", "created_by": AUTHOR}], "claims": []}
    report = write(path, records, {paper: data}, project_id=uuid4())

    with zipfile.ZipFile(path) as archive:
        assert archive.testzip() is None
        manifest = json.loads(archive.read("manifest.json"))
        names = set(archive.namelist())
        assert set(manifest["files"]) == names - {"manifest.json"}
        for name, described in manifest["files"].items():
            content = archive.read(name)
            assert described["sha256"] == hashlib.sha256(content).hexdigest(), name
            assert described["size_bytes"] == len(content), name
        assert archive.read(file_name(paper)) == data
        people = archive.read("records/people.jsonl").decode().splitlines()
        assert "one project" in archive.read("README.txt").decode()
    assert manifest["format"] == "research-intelligence-export"
    assert manifest["schema_version"] == "1.0"
    assert manifest["scope"]["kind"] == "project"
    assert manifest["counts"] == {"papers": 1, "claims": 0, "people": 1, "files": 1}
    assert manifest["counts"] == report.counts
    assert manifest["missing_files"] == []
    assert json.loads(people[0]) == {"id": str(AUTHOR), "display_name": "A. Researcher"}


def test_records_are_one_json_object_per_line_with_exact_numbers() -> None:
    identifier = uuid4()
    line = to_json_line(
        {
            "id": identifier,
            "value": Decimal("94.10"),
            "at": NOW,
            "on": date(2026, 12, 24),
            "title": "Größe\nzwei",
            "nothing": None,
            "extra": {"page": 7},
        }
    )
    assert line.endswith(b"\n")
    assert line.count(b"\n") == 1
    assert json.loads(line) == {
        "id": str(identifier),
        "value": "94.10",
        "at": "2026-12-24T10:30:00+00:00",
        "on": "2026-12-24",
        "title": "Größe\nzwei",
        "nothing": None,
        "extra": {"page": 7},
    }
    with pytest.raises(TypeError, match="bytes cannot be exported"):
        to_json_line({"key": b"sealed"})


@pytest.mark.parametrize(
    ("title", "slug"),
    [
        ("../../etc/passwd", "etc-passwd"),
        ("C:\\Windows\\system32", "c-windows-system32"),
        ("CON", "con"),
        ("Über große Modelle: a/b", "uber-groe-modelle-a-b"),
        ("世界模型", "paper"),
        ("", "paper"),
        ("a" * 300, "a" * 60),
    ],
)
def test_a_file_name_from_a_title_is_safe_to_unpack_anywhere(title: str, slug: str) -> None:
    file = exported_file(title)
    assert file_name(file) == f"files/{slug}-{file.asset_id}.pdf"


def test_a_missing_or_damaged_original_is_reported_and_does_not_stop_the_export(
    tmp_path: Path,
) -> None:
    good, gone, changed = exported_file("Good"), exported_file("Gone"), exported_file("Changed")
    files = {good: b"%PDF-1.7 one", gone: None, changed: b"something else"}
    report = write(tmp_path / "export.zip", {"papers": []}, files)
    assert report.missing == [
        {"asset_id": str(gone.asset_id), "problem": "not in the store"},
        {"asset_id": str(changed.asset_id), "problem": "the stored bytes were changed"},
    ]
    with zipfile.ZipFile(tmp_path / "export.zip") as archive:
        assert json.loads(archive.read("manifest.json"))["missing_files"] == report.missing
        assert file_name(good) in archive.namelist()
        assert file_name(gone) not in archive.namelist()
