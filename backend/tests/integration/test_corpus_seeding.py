"""``seed-corpus``: public papers loaded into a workspace through the normal upload, with a
fake source in place of arXiv (no network); and ``reingest``, which queues them all again."""

import json
from collections.abc import Sequence
from datetime import date
from pathlib import Path
from typing import Any

import pytest

from app import cli
from app.core.config import Settings
from app.domain.common.errors import PayloadTooLargeError, UnavailableError
from app.domain.library.corpus import SourceRecord
from tests.integration.conftest import Lab, TestDatabaseSettings
from tests.support.pdf import sample_paper, second_paper

WORLDSIM = "WorldSim: Latent Video World Models"
DREAMFLOW = "DreamFlow: Diffusion World Models for Driving"


class FakeSource:
    """What arXiv would answer: three papers it knows, one of them unavailable for download."""

    def __init__(self) -> None:
        self.papers = {
            "1111.00001": (WORLDSIM, sample_paper(title=WORLDSIM)),
            "1111.00002": (DREAMFLOW, second_paper()),
            "1111.00003": ("Something Else Entirely", sample_paper(marker="other")),
            "1111.00005": ("A Paper Being Withdrawn", b""),
        }
        self.fetched: list[str] = []
        # The day the first version of every paper appeared, which gives it its year.
        self.published: date | None = date(2019, 5, 1)

    def describe(self, arxiv_ids: Sequence[str]) -> dict[str, SourceRecord]:
        return {
            arxiv_id: SourceRecord(
                arxiv_id,
                "v3",
                self.papers[arxiv_id][0],
                f"https://arxiv.org/pdf/{arxiv_id}v3",
                f"https://arxiv.org/abs/{arxiv_id}v3",
                published=self.published,
                updated=date(2020, 2, 3),
            )
            for arxiv_id in arxiv_ids
            if arxiv_id in self.papers
        }

    def fetch(self, record: SourceRecord, max_bytes: int) -> bytes:
        self.fetched.append(record.arxiv_id)
        data = self.papers[record.arxiv_id][1]
        if not data:
            raise UnavailableError(f"the PDF of {record.versioned_id} could not be downloaded")
        if len(data) > max_bytes:
            raise PayloadTooLargeError("too large")
        return data


def write_corpus(directory: Path, *entries: tuple[str, str]) -> Path:
    path = directory / "tiny.json"
    papers = [{"arxiv_id": arxiv_id, "title": title} for arxiv_id, title in entries]
    corpus = {"name": "tiny", "description": "Two world models.", "papers": papers}
    path.write_text(json.dumps(corpus), encoding="utf-8")
    return path


@pytest.fixture
def source(
    test_database: TestDatabaseSettings, object_root: Path, monkeypatch: pytest.MonkeyPatch
) -> FakeSource:
    assert test_database.app_database_url is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=test_database.app_database_url,
        storage_backend="filesystem",
        storage_path=str(object_root),
        upload_max_bytes=2 * 1024 * 1024,
        vector_backend="memory",  # the command needs no search index
    )
    fake = FakeSource()
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    monkeypatch.setattr(cli, "_paper_source", lambda _arguments: fake)
    return fake


def seed(
    capsys: pytest.CaptureFixture[str], corpus: Path, subject: str, *options: str
) -> tuple[int, dict[str, Any] | None, str]:
    status = cli.main(
        ["seed-corpus", "--corpus", str(corpus), "--subject", subject,
         "--workspace-name", "Seeded", *options]
    )  # fmt: skip
    captured = capsys.readouterr()
    return status, json.loads(captured.out) if captured.out else None, captured.err


def statuses(summary: dict[str, Any]) -> dict[str, str]:
    return {paper["arxiv_id"]: paper["status"] for paper in summary["papers"]}


def test_a_corpus_is_loaded_once_into_a_workspace_and_a_project(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(
        tmp_path,
        ("1111.00001", "WorldSim: latent video world models"),
        ("1111.00002", DREAMFLOW),
        ("1111.00003", "The Title Somebody Expected"),
        ("1111.00004", "Not On arXiv"),
        ("1111.00005", "A Paper Being Withdrawn"),
    )
    admin = f"{alpha.slug}-admin"
    project = ("--project-name", "Reading list")

    # A dry run checks every entry and writes nothing.
    status, summary, _ = seed(capsys, corpus, admin, *project, "--dry-run")
    assert status == 0
    assert summary is not None
    assert summary["workspace_id"] is None
    assert statuses(summary) == {
        "1111.00001": "verified",
        "1111.00002": "verified",
        "1111.00003": "skipped",
        "1111.00004": "skipped",
        "1111.00005": "verified",
    }
    assert source.fetched == []
    names = [item["name"] for item in alpha.admin.get("/workspaces")["items"]]
    assert "Seeded" not in names

    status, summary, progress = seed(capsys, corpus, admin, *project)
    assert status == 0
    assert summary is not None
    assert summary["workspace_created"] is True
    assert summary["project_created"] is True
    assert summary["counts"] == {"uploaded": 2, "already_present": 0, "verified": 0, "skipped": 3}
    reasons = {paper["arxiv_id"]: paper["reason"] for paper in summary["papers"]}
    assert reasons["1111.00003"] == "arXiv records this identifier as 'Something Else Entirely'"
    assert reasons["1111.00004"] == "arXiv has no paper with this identifier"
    assert reasons["1111.00005"] == "the PDF of 1111.00005v3 could not be downloaded"
    assert "uploaded" in progress
    assert "pnpm api:worker" in summary["next"]

    workspace, project_id = summary["workspace_id"], summary["project_id"]
    jobs = alpha.admin.get(f"/workspaces/{workspace}/ingestion-jobs")["items"]
    assert len(jobs) == 2
    assert {job["state"] for job in jobs} == {"UPLOADED"}  # waiting for the worker
    papers = alpha.admin.get(f"/workspaces/{workspace}/projects/{project_id}/papers")["items"]
    # The title arXiv records is kept, not the spelling in the corpus file.
    assert sorted(paper["title"] for paper in papers) == [DREAMFLOW, WORLDSIM]
    first = next(paper for paper in papers if paper["title"] == WORLDSIM)
    assert first["identifiers"] == [{"scheme": "arxiv_id", "value": "1111.00001"}]
    assert first["access_basis"] == "open"
    assert first["year"] == 2019
    versions = alpha.admin.get(f"/workspaces/{workspace}/papers/{first['id']}/versions")["items"]
    assert [(v["version_label"], v["version_kind"], v["source"]) for v in versions] == [
        ("arXiv v3", "preprint", "arxiv")
    ]
    version = alpha.admin.get(f"/workspaces/{workspace}/paper-versions/{versions[0]['id']}")
    assert version["primary_asset"]["origin_url"] == "https://arxiv.org/abs/1111.00001v3"
    assert version["released_at"] == "2020-02-03"

    # Again: the same workspace and project, nothing new stored and no new job.
    status, summary, _ = seed(capsys, corpus, admin, *project)
    assert status == 0
    assert summary is not None
    assert (summary["workspace_id"], summary["project_id"]) == (workspace, project_id)
    assert summary["workspace_created"] is False
    assert summary["project_created"] is False
    assert summary["counts"]["already_present"] == 2
    assert len(alpha.admin.get(f"/workspaces/{workspace}/ingestion-jobs")["items"]) == 2
    selected = alpha.admin.get(f"/workspaces/{workspace}/projects/{project_id}/papers")["items"]
    assert len(selected) == 2


def test_a_paper_loaded_without_a_year_takes_it_on_the_next_run_and_keeps_it(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(tmp_path, ("1111.00001", WORLDSIM))
    admin = f"{alpha.slug}-admin"

    def years(workspace: str) -> list[int | None]:
        papers = alpha.admin.get(f"/workspaces/{workspace}/papers")["items"]
        return [paper["year"] for paper in papers]

    source.published = None  # loaded before arXiv's dates were recorded
    status, summary, _ = seed(capsys, corpus, admin)
    assert status == 0
    assert summary is not None
    workspace = summary["workspace_id"]
    assert years(workspace) == [None]

    source.published = date(2019, 5, 1)
    status, summary, _ = seed(capsys, corpus, admin)
    assert status == 0
    assert summary is not None
    assert summary["counts"]["already_present"] == 1
    assert years(workspace) == [2019]

    # A year the paper already has is never replaced.
    source.published = date(2023, 1, 1)
    seed(capsys, corpus, admin)
    assert years(workspace) == [2019]


def test_the_command_needs_a_registered_user_with_the_right_to_upload(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(tmp_path, ("1111.00001", WORLDSIM))

    status, summary, error = seed(capsys, corpus, "nobody-registered-this")
    assert (status, summary) == (1, None)
    assert "not registered" in error

    # A viewer may neither create the workspace nor upload into one that exists.
    status, _, error = seed(capsys, corpus, f"{alpha.slug}-viewer")
    assert status == 1
    assert "may not create workspaces" in error
    assert seed(capsys, corpus, f"{alpha.slug}-admin")[0] == 0
    status, _, error = seed(capsys, corpus, f"{alpha.slug}-viewer")
    assert status == 1
    assert "write_library" in error


def test_a_run_that_loads_nothing_fails(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(tmp_path, ("1111.00004", "Not On arXiv"))
    status, summary, _ = seed(capsys, corpus, f"{alpha.slug}-admin")
    assert status == 1
    assert summary is not None
    assert summary["counts"]["skipped"] == 1
    assert "next" not in summary

    # A corpus file that does not validate stops before anything is asked.
    broken = tmp_path / "broken.json"
    broken.write_text('{"name": "x"}', encoding="utf-8")
    status, summary, error = seed(capsys, broken, f"{alpha.slug}-admin")
    assert (status, summary) == (1, None)
    assert "broken.json is not a valid corpus" in error


def reingest(
    capsys: pytest.CaptureFixture[str], subject: str, workspace_id: str, *options: str
) -> tuple[int, dict[str, Any] | None, str]:
    status = cli.main(
        ["reingest", "--subject", subject, "--workspace-id", workspace_id, *options]
    )  # fmt: skip
    captured = capsys.readouterr()
    return status, json.loads(captured.out) if captured.out else None, captured.err


def test_reingest_queues_every_paper_again_and_skips_those_still_in_progress(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(tmp_path, ("1111.00001", WORLDSIM), ("1111.00002", DREAMFLOW))
    admin = f"{alpha.slug}-admin"
    _, seeded, _ = seed(capsys, corpus, admin)
    assert seeded is not None
    workspace = seeded["workspace_id"]
    jobs = f"/workspaces/{workspace}/ingestion-jobs"
    first = alpha.admin.get(jobs)["items"]

    # The uploads are still waiting for the worker, so nothing new is queued.
    status, summary, _ = reingest(capsys, admin, workspace)
    assert status == 0
    assert summary is not None
    assert (summary["queued"], summary["skipped"]) == (0, 2)
    assert {paper["skipped_reason"] for paper in summary["papers"]} == {
        "this paper version is already being ingested; wait for that job or cancel it"
    }
    assert "next" not in summary

    # Once those jobs are over, every paper is queued again, once.
    for job in first:
        alpha.admin.post(f"{jobs}/{job['id']}/cancel", {}, 200)
    status, summary, _ = reingest(capsys, admin, workspace)
    assert status == 0
    assert summary is not None
    assert (summary["queued"], summary["skipped"]) == (2, 0)
    assert sorted(paper["title"] for paper in summary["papers"]) == [DREAMFLOW, WORLDSIM]
    assert "pnpm api:worker" in summary["next"]
    queued = [job for job in alpha.admin.get(jobs)["items"] if job["state"] == "UPLOADED"]
    assert sorted(job["id"] for job in queued) == sorted(
        paper["job_id"] for paper in summary["papers"]
    )

    status, summary, _ = reingest(capsys, admin, workspace, "--limit", "1")
    assert summary is not None
    assert len(summary["papers"]) == 1


def test_reingest_needs_the_right_to_write_the_library(
    alpha: Lab, source: FakeSource, capsys: pytest.CaptureFixture[str], tmp_path: Path
) -> None:
    corpus = write_corpus(tmp_path, ("1111.00001", WORLDSIM))
    _, seeded, _ = seed(capsys, corpus, f"{alpha.slug}-admin")
    assert seeded is not None

    status, summary, error = reingest(capsys, f"{alpha.slug}-viewer", seeded["workspace_id"])
    assert (status, summary) == (1, None)
    assert "write_library" in error
    status, _, error = reingest(
        capsys, f"{alpha.slug}-admin", seeded["workspace_id"], "--limit", "0"
    )
    assert status == 1
    assert "--limit" in error
