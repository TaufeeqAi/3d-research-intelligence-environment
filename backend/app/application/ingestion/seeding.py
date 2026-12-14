"""Loading a seed corpus of public papers into a workspace.

Every paper goes through the same upload as a person's upload (``IngestionService.upload``):
it is stored once per workspace by content hash, gets an ingestion job, and the worker parses,
extracts and indexes it like any other. Nothing here bypasses permissions: the papers are
uploaded on behalf of a registered user, who needs the rights the API would ask for.

Before anything is downloaded the source is asked what it records for each identifier, and an
entry whose title does not match is skipped with the reason. A corpus file with a mistyped
identifier therefore never loads some other paper under the expected title.
"""

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum
from uuid import UUID

from app.application.identity.service import IdentityService
from app.application.ingestion.service import IngestionService, UploadPaper
from app.application.ports import PaperSource
from app.domain.common.errors import (
    ConflictError,
    InvalidInputError,
    PermissionDeniedError,
    UnavailableError,
)
from app.domain.identity.models import Principal, Project, Workspace
from app.domain.identity.policy import Permission, is_allowed
from app.domain.library.corpus import Corpus, CorpusEntry, SourceRecord, titles_match
from app.domain.vocabulary import (
    AccessBasis,
    PaperIdentifierScheme,
    VersionKind,
    VersionSource,
)


class SeedStatus(StrEnum):
    UPLOADED = "uploaded"
    ALREADY_PRESENT = "already_present"
    # Dry run: the source knows the paper under the expected title; nothing was downloaded.
    VERIFIED = "verified"
    SKIPPED = "skipped"


@dataclass(frozen=True, slots=True)
class SeedOutcome:
    arxiv_id: str
    title: str
    status: SeedStatus
    version: str | None = None
    paper_id: UUID | None = None
    reason: str | None = None


@dataclass(frozen=True, slots=True)
class SeedReport:
    corpus: str
    dry_run: bool
    workspace_id: UUID | None
    workspace_created: bool
    project_id: UUID | None
    project_created: bool
    outcomes: tuple[SeedOutcome, ...]

    def count(self, status: SeedStatus) -> int:
        return sum(1 for outcome in self.outcomes if outcome.status is status)

    @property
    def loaded(self) -> int:
        """Papers that are in the workspace after the run, new or not."""
        return self.count(SeedStatus.UPLOADED) + self.count(SeedStatus.ALREADY_PRESENT)


type Progress = Callable[[int, int, SeedOutcome], None]


def _silent(_index: int, _total: int, _outcome: SeedOutcome) -> None:
    return None


class CorpusSeeder:
    def __init__(
        self,
        identity: IdentityService,
        ingestion: IngestionService,
        source: PaperSource,
        *,
        max_bytes: int,
    ) -> None:
        self._identity = identity
        self._ingestion = ingestion
        self._source = source
        self._max_bytes = max_bytes

    def seed(
        self,
        principal: Principal,
        corpus: Corpus,
        *,
        workspace_name: str,
        project_name: str | None = None,
        organization_id: UUID | None = None,
        dry_run: bool = False,
        limit: int | None = None,
        progress: Progress = _silent,
    ) -> SeedReport:
        """Load the corpus into the named workspace, and into the named project when one is
        given. Both are reused when they exist and created when they do not (not on a dry run,
        which writes nothing and downloads nothing).

        A paper that cannot be had is skipped with its reason; the others are still loaded.
        Raises UnavailableError when the source cannot be asked at all.
        """
        if limit is not None and limit < 1:
            raise InvalidInputError("limit must be at least 1")
        workspace_name = workspace_name.strip()
        if not workspace_name:
            raise InvalidInputError("the workspace name must not be empty")
        entries = corpus.papers[:limit] if limit is not None else corpus.papers
        records = self._source.describe([entry.arxiv_id for entry in entries])

        workspace, workspace_created = self._workspace(
            principal, workspace_name, organization_id, create=not dry_run
        )
        project: Project | None = None
        project_created = False
        if project_name is not None and workspace is not None:
            project, project_created = self._project(
                principal, workspace, project_name, corpus, create=not dry_run
            )

        outcomes: list[SeedOutcome] = []
        for index, entry in enumerate(entries, start=1):
            outcome = self._verify(entry, records.get(entry.arxiv_id))
            if outcome.status is SeedStatus.VERIFIED and not dry_run:
                record = records[entry.arxiv_id]
                assert workspace is not None  # noqa: S101 - created above when not a dry run
                outcome = self._load(principal, workspace, project, record)
            outcomes.append(outcome)
            progress(index, len(entries), outcome)

        return SeedReport(
            corpus=corpus.name,
            dry_run=dry_run,
            workspace_id=workspace.id if workspace else None,
            workspace_created=workspace_created,
            project_id=project.id if project else None,
            project_created=project_created,
            outcomes=tuple(outcomes),
        )

    # ------------------------------------------------------------------ steps
    @staticmethod
    def _verify(entry: CorpusEntry, record: SourceRecord | None) -> SeedOutcome:
        if record is None:
            return SeedOutcome(
                entry.arxiv_id,
                entry.title,
                SeedStatus.SKIPPED,
                reason="arXiv has no paper with this identifier",
            )
        if not titles_match(entry.title, record.title):
            return SeedOutcome(
                entry.arxiv_id,
                entry.title,
                SeedStatus.SKIPPED,
                version=record.version,
                reason=f"arXiv records this identifier as '{record.title}'",
            )
        return SeedOutcome(entry.arxiv_id, record.title, SeedStatus.VERIFIED, record.version)

    def _load(
        self,
        principal: Principal,
        workspace: Workspace,
        project: Project | None,
        record: SourceRecord,
    ) -> SeedOutcome:
        def skipped(reason: str) -> SeedOutcome:
            return SeedOutcome(
                record.arxiv_id, record.title, SeedStatus.SKIPPED, record.version, reason=reason
            )

        try:
            data = self._source.fetch(record, self._max_bytes)
        except (UnavailableError, InvalidInputError) as error:
            return skipped(error.detail)
        try:
            upload = self._ingestion.upload(
                principal,
                workspace.id,
                UploadPaper(
                    data=data,
                    filename=f"{record.versioned_id}.pdf",
                    # The title arXiv records is the paper's title; the parser does not guess.
                    title=record.title,
                    identifiers=[(PaperIdentifierScheme.ARXIV_ID, record.arxiv_id)],
                    version_label=f"arXiv {record.version}",
                    version_kind=VersionKind.PREPRINT,
                    source=VersionSource.ARXIV,
                    access_basis=AccessBasis.OPEN,
                    origin_url=record.abstract_url,
                    year=record.published.year if record.published else None,
                    released_at=record.updated,
                ),
            )
        except (InvalidInputError, ConflictError) as error:
            # A file the upload refuses, or identifiers that already name two papers.
            return skipped(error.detail)
        if project is not None:
            self._identity.add_paper_to_project(
                principal, workspace.id, project.id, upload.paper_id
            )
        return SeedOutcome(
            record.arxiv_id,
            record.title,
            SeedStatus.UPLOADED if upload.created else SeedStatus.ALREADY_PRESENT,
            record.version,
            upload.paper_id,
        )

    def _workspace(
        self,
        principal: Principal,
        name: str,
        organization_id: UUID | None,
        *,
        create: bool,
    ) -> tuple[Workspace | None, bool]:
        matches = [
            workspace
            for workspace in self._identity.list_workspaces(principal)
            if workspace.name == name
            and (organization_id is None or workspace.organization_id == organization_id)
        ]
        if len(matches) > 1:
            raise ConflictError(
                f"{len(matches)} workspaces are named '{name}'; name the organization"
            )
        if matches:
            return matches[0], False
        if not create:
            return None, False
        organization = organization_id or self._organization(principal)
        return self._identity.create_workspace(principal, organization, name), True

    @staticmethod
    def _organization(principal: Principal) -> UUID:
        allowed = [
            organization
            for organization in principal.roles
            if is_allowed(principal, organization, Permission.MANAGE_WORKSPACES)
        ]
        if not allowed:
            raise PermissionDeniedError(
                "this user may not create workspaces; name an existing workspace"
            )
        if len(allowed) > 1:
            raise InvalidInputError(
                "this user may create workspaces in several organizations; name one"
            )
        return allowed[0]

    def _project(
        self,
        principal: Principal,
        workspace: Workspace,
        name: str,
        corpus: Corpus,
        *,
        create: bool,
    ) -> tuple[Project | None, bool]:
        name = name.strip()
        if not name:
            raise InvalidInputError("the project name must not be empty")
        for project in self._identity.list_projects(principal, workspace.id):
            if project.name == name:
                return project, False
        if not create:
            return None, False
        created = self._identity.create_project(
            principal, workspace.id, name=name, description=corpus.description
        )
        return created, True
