"""The paper library: publications, versions, parse runs and evidence spans.

Nothing here calls a model. Everything can be registered by a person or a script, which is what
the canonical data platform has to prove before extraction is built on top of it.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from uuid import UUID

from app.application.access import Clock, check_page, open_workspace, utc_now
from app.application.ports import UnitOfWork, UnitOfWorkFactory
from app.domain.common.errors import ConflictError, InvalidInputError, NotFoundError
from app.domain.common.ids import new_id
from app.domain.common.text import require_sha256
from app.domain.identity.models import Principal
from app.domain.identity.policy import Permission
from app.domain.library.identifiers import PaperIdentifier, normalize_identifier
from app.domain.library.models import (
    BoundingBox,
    CellRef,
    DocumentAsset,
    EvidenceSpan,
    Paper,
    PaperVersion,
    ParseRun,
    storage_key_for,
)
from app.domain.vocabulary import (
    AccessBasis,
    AssetKind,
    PaperIdentifierScheme,
    ParseStatus,
    PublicationType,
    RetractionStatus,
    SpanKind,
    VersionKind,
    VersionSource,
)

# Enough for one page of any list that shows a paper name next to its records.
MAX_DESCRIBED_VERSIONS = 200

DEFAULT_COORDINATE_SYSTEM = "pdf_points_origin_top_left"


@dataclass(frozen=True, slots=True)
class RegisterPaper:
    title: str
    publication_type: PublicationType = PublicationType.OTHER
    venue: str | None = None
    year: int | None = None
    license: str | None = None
    access_basis: AccessBasis = AccessBasis.UNKNOWN
    redistribution_allowed: bool = False
    identifiers: Sequence[tuple[PaperIdentifierScheme, str]] = ()


@dataclass(frozen=True, slots=True)
class RegisterVersion:
    version_label: str
    source: VersionSource
    sha256: str
    byte_size: int
    media_type: str
    version_kind: VersionKind = VersionKind.UNKNOWN
    released_at: date | None = None
    supersedes_version_id: UUID | None = None
    page_count: int | None = None
    origin_url: str | None = None
    asset_kind: AssetKind = AssetKind.PRIMARY_PDF


@dataclass(frozen=True, slots=True)
class RegisterParseRun:
    parser_name: str
    parser_version: str
    status: ParseStatus = ParseStatus.SUCCEEDED
    parser_config_hash: str | None = None
    output_hash: str | None = None


@dataclass(frozen=True, slots=True)
class CreateSpan:
    span_kind: SpanKind
    page_start: int
    page_end: int
    exact_text: str
    char_start: int | None = None
    char_end: int | None = None
    table_id: UUID | None = None
    cell_refs: Sequence[CellRef] | None = None
    bounding_boxes: Sequence[BoundingBox] = ()
    section_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class PaperRecord:
    paper: Paper
    identifiers: list[PaperIdentifier] = field(default_factory=list)
    # False when an existing paper was returned instead of creating a new one.
    created: bool = True


@dataclass(frozen=True, slots=True)
class VersionRecord:
    version: PaperVersion
    primary_asset: DocumentAsset | None
    created: bool = True


class LibraryService:
    def __init__(self, uow: UnitOfWorkFactory, clock: Clock = utc_now) -> None:
        self._uow = uow
        self._clock = clock

    # ---------------------------------------------------------------------- papers
    def register_paper(
        self, principal: Principal, workspace_id: UUID, command: RegisterPaper
    ) -> PaperRecord:
        """Register a publication. Idempotent on its identifiers within the workspace."""
        title = command.title.strip()
        if not title:
            raise InvalidInputError("title must not be empty")
        identifiers = list(
            dict.fromkeys(normalize_identifier(scheme, raw) for scheme, raw in command.identifiers)
        )
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            matches = uow.library.find_papers_by_identifiers(workspace_id, identifiers)
            if len(matches) > 1:
                raise ConflictError(
                    "these identifiers belong to different papers already in the library"
                )
            if matches:
                existing = self._paper(uow, workspace_id, next(iter(matches)))
                uow.library.add_identifiers(existing, identifiers)
                known = uow.library.identifiers_of([existing.id]).get(existing.id, [])
                return PaperRecord(existing, known, created=False)

            paper = Paper(
                id=new_id(),
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                title=title,
                publication_type=command.publication_type,
                venue=command.venue,
                year=command.year,
                retraction_status=RetractionStatus.NONE,
                license=command.license,
                access_basis=command.access_basis,
                redistribution_allowed=command.redistribution_allowed,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.library.add_paper(paper)
            uow.library.add_identifiers(paper, identifiers)
            uow.activity.record(
                actor=principal,
                action="paper.registered",
                object_type="paper",
                object_id=paper.id,
                workspace_id=workspace.id,
                after={
                    "title": paper.title,
                    "identifiers": [f"{i.scheme.value}:{i.value}" for i in identifiers],
                },
            )
        return PaperRecord(paper, identifiers)

    def get_paper(self, principal: Principal, workspace_id: UUID, paper_id: UUID) -> PaperRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            paper = self._paper(uow, workspace_id, paper_id)
            return PaperRecord(paper, uow.library.identifiers_of([paper.id]).get(paper.id, []))

    def list_papers(
        self, principal: Principal, workspace_id: UUID, *, limit: int = 50, offset: int = 0
    ) -> list[PaperRecord]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            papers = uow.library.list_papers(workspace_id, limit, offset)
            identifiers = uow.library.identifiers_of([paper.id for paper in papers])
            return [PaperRecord(paper, identifiers.get(paper.id, [])) for paper in papers]

    # -------------------------------------------------------------------- versions
    def register_version(
        self, principal: Principal, workspace_id: UUID, paper_id: UUID, command: RegisterVersion
    ) -> VersionRecord:
        """Register one revision of a paper, defined by the bytes of its primary file.

        The same bytes registered again return the existing version. Different bytes are always
        a new version, even under the same label (ontology §3.2).
        """
        sha256 = require_sha256(command.sha256, "sha256")
        label = command.version_label.strip()
        if not label:
            raise InvalidInputError("version_label must not be empty")
        if command.byte_size <= 0:
            raise InvalidInputError("byte_size must be positive")
        if command.page_count is not None and command.page_count <= 0:
            raise InvalidInputError("page_count must be positive")
        if not command.media_type.strip():
            raise InvalidInputError("media_type must not be empty")

        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            paper = self._paper(uow, workspace_id, paper_id)

            existing = uow.library.find_version_by_hash(workspace_id, sha256)
            if existing is not None:
                if existing.paper_id != paper.id:
                    raise ConflictError(
                        f"these bytes are already registered as a version of paper "
                        f"{existing.paper_id}"
                    )
                return VersionRecord(
                    existing, self._primary_asset(uow, workspace_id, existing), created=False
                )

            if command.supersedes_version_id is not None:
                previous = uow.library.get_version(workspace_id, command.supersedes_version_id)
                if previous is None or previous.paper_id != paper.id:
                    raise InvalidInputError(
                        "supersedes_version_id must be a version of the same paper"
                    )

            now = self._clock()
            version_id = new_id()
            asset_id = new_id()
            asset = DocumentAsset(
                id=asset_id,
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_version_id=version_id,
                asset_kind=command.asset_kind,
                storage_key=storage_key_for(workspace.tenant_id, workspace.id, asset_id, sha256),
                sha256=sha256,
                byte_size=command.byte_size,
                media_type=command.media_type.strip(),
                page_count=command.page_count,
                origin_url=command.origin_url,
                created_at=now,
                created_by=principal.user_id,
            )
            version = PaperVersion(
                id=version_id,
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_id=paper.id,
                version_label=label,
                version_kind=command.version_kind,
                source=command.source,
                released_at=command.released_at,
                supersedes_version_id=command.supersedes_version_id,
                primary_asset_id=asset.id,
                content_hash=sha256,
                created_at=now,
                created_by=principal.user_id,
            )
            uow.library.add_version(version, asset)
            uow.activity.record(
                actor=principal,
                action="paper_version.registered",
                object_type="paper_version",
                object_id=version.id,
                workspace_id=workspace.id,
                after={
                    "paper_id": str(paper.id),
                    "version_label": label,
                    "content_hash": sha256,
                },
            )
        return VersionRecord(version, asset)

    def list_versions(
        self, principal: Principal, workspace_id: UUID, paper_id: UUID
    ) -> list[PaperVersion]:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._paper(uow, workspace_id, paper_id)
            return uow.library.list_versions(workspace_id, paper_id)

    def describe_versions(
        self, principal: Principal, workspace_id: UUID, version_ids: Sequence[UUID]
    ) -> list[tuple[PaperVersion, Paper]]:
        """Versions with their papers, for showing names next to records that cite a version.

        Identifiers that are not versions in this workspace are left out, not reported.
        """
        if len(version_ids) > MAX_DESCRIBED_VERSIONS:
            raise InvalidInputError(f"at most {MAX_DESCRIBED_VERSIONS} versions at a time")
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            return uow.library.describe_versions(workspace_id, set(version_ids))

    def get_version(
        self, principal: Principal, workspace_id: UUID, version_id: UUID
    ) -> VersionRecord:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            version = self._version(uow, workspace_id, version_id)
            return VersionRecord(version, self._primary_asset(uow, workspace_id, version))

    # ------------------------------------------------------------------ parse runs
    def register_parse_run(
        self, principal: Principal, workspace_id: UUID, version_id: UUID, command: RegisterParseRun
    ) -> ParseRun:
        """Record that a parser was run over the primary file of a version."""
        if not command.parser_name.strip() or not command.parser_version.strip():
            raise InvalidInputError("parser_name and parser_version must not be empty")
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            version = self._version(uow, workspace_id, version_id)
            if version.primary_asset_id is None:  # pragma: no cover - the database forbids it
                raise InvalidInputError("this version has no primary asset to parse")
            parse_run = ParseRun(
                id=new_id(),
                tenant_id=workspace.tenant_id,
                workspace_id=workspace.id,
                paper_version_id=version.id,
                asset_id=version.primary_asset_id,
                parser_name=command.parser_name.strip(),
                parser_version=command.parser_version.strip(),
                parser_config_hash=(
                    require_sha256(command.parser_config_hash, "parser_config_hash")
                    if command.parser_config_hash
                    else None
                ),
                output_storage_key=None,
                output_hash=(
                    require_sha256(command.output_hash, "output_hash")
                    if command.output_hash
                    else None
                ),
                status=command.status,
                page_coordinate_system=DEFAULT_COORDINATE_SYSTEM,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.library.add_parse_run(parse_run)
            uow.activity.record(
                actor=principal,
                action="parse_run.registered",
                object_type="parse_run",
                object_id=parse_run.id,
                workspace_id=workspace.id,
                after={
                    "paper_version_id": str(version.id),
                    "parser": f"{parse_run.parser_name} {parse_run.parser_version}",
                    "status": parse_run.status.value,
                },
            )
        return parse_run

    # ----------------------------------------------------------------------- spans
    def create_span(
        self, principal: Principal, workspace_id: UUID, parse_run_id: UUID, command: CreateSpan
    ) -> EvidenceSpan:
        """Record an exact location in a paper version as evidence.

        The comparison text and its hash are computed here, never taken from the caller.
        """
        with self._uow.begin(principal.tenant_id) as uow:
            workspace = open_workspace(uow, principal, workspace_id, Permission.WRITE_LIBRARY)
            parse_run = uow.library.get_parse_run(workspace_id, parse_run_id)
            if parse_run is None:
                raise NotFoundError("parse run", parse_run_id)
            asset = uow.library.get_asset(workspace_id, parse_run.asset_id)
            span = EvidenceSpan.create(
                parse_run=parse_run,
                span_kind=command.span_kind,
                page_start=command.page_start,
                page_end=command.page_end,
                exact_text=command.exact_text,
                char_start=command.char_start,
                char_end=command.char_end,
                table_id=command.table_id,
                cell_refs=command.cell_refs,
                bounding_boxes=command.bounding_boxes,
                section_id=command.section_id,
                page_count=asset.page_count if asset else None,
                created_at=self._clock(),
                created_by=principal.user_id,
            )
            uow.library.add_span(span)
            uow.activity.record(
                actor=principal,
                action="evidence_span.created",
                object_type="evidence_span",
                object_id=span.id,
                workspace_id=workspace.id,
                after={
                    "paper_version_id": str(span.paper_version_id),
                    "span_kind": span.span_kind.value,
                    "pages": [span.page_start, span.page_end],
                    "content_hash": span.content_hash,
                },
            )
        return span

    def get_span(self, principal: Principal, workspace_id: UUID, span_id: UUID) -> EvidenceSpan:
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            span = uow.library.get_span(workspace_id, span_id)
            if span is None:
                raise NotFoundError("evidence span", span_id)
            return span

    def list_spans(
        self,
        principal: Principal,
        workspace_id: UUID,
        version_id: UUID,
        *,
        limit: int = 50,
        offset: int = 0,
    ) -> list[EvidenceSpan]:
        check_page(limit, offset)
        with self._uow.begin(principal.tenant_id) as uow:
            open_workspace(uow, principal, workspace_id, Permission.READ)
            self._version(uow, workspace_id, version_id)
            return uow.library.list_spans(workspace_id, version_id, limit, offset)

    # --------------------------------------------------------------------- helpers
    @staticmethod
    def _paper(uow: UnitOfWork, workspace_id: UUID, paper_id: UUID) -> Paper:
        paper = uow.library.get_paper(workspace_id, paper_id)
        if paper is None:
            raise NotFoundError("paper", paper_id)
        return paper

    @staticmethod
    def _version(uow: UnitOfWork, workspace_id: UUID, version_id: UUID) -> PaperVersion:
        version = uow.library.get_version(workspace_id, version_id)
        if version is None:
            raise NotFoundError("paper version", version_id)
        return version

    @staticmethod
    def _primary_asset(
        uow: UnitOfWork, workspace_id: UUID, version: PaperVersion
    ) -> DocumentAsset | None:
        if version.primary_asset_id is None:
            return None
        return uow.library.get_asset(workspace_id, version.primary_asset_id)
