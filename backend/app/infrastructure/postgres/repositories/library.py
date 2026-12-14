from collections import defaultdict
from collections.abc import Collection, Sequence
from uuid import UUID

from sqlalchemy import Connection, insert, select, tuple_, update
from sqlalchemy.dialects.postgresql import distinct_on
from sqlalchemy.dialects.postgresql import insert as upsert

from app.domain.common.ids import new_id
from app.domain.documents.models import DocumentFigure, DocumentSection, DocumentTable
from app.domain.library.identifiers import PaperIdentifier
from app.domain.library.models import DocumentAsset, EvidenceSpan, Paper, PaperVersion, ParseRun
from app.domain.vocabulary import PaperIdentifierScheme, ParseStatus
from app.infrastructure.postgres.mapping import to_model, to_values
from app.infrastructure.postgres.tables.evidence import source_spans
from app.infrastructure.postgres.tables.publications import (
    document_assets,
    document_figures,
    document_sections,
    document_tables,
    paper_authors,
    paper_identifiers,
    paper_versions,
    papers,
    parse_runs,
)


class PostgresLibraryRepository:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    # ---------------------------------------------------------------------- papers
    def add_paper(self, paper: Paper) -> None:
        self._connection.execute(insert(papers).values(to_values(paper, papers)))

    def get_paper(self, workspace_id: UUID, paper_id: UUID) -> Paper | None:
        row = self._connection.execute(
            select(papers).where(papers.c.workspace_id == workspace_id, papers.c.id == paper_id)
        ).one_or_none()
        return to_model(Paper, row) if row else None

    def list_papers(self, workspace_id: UUID, limit: int, offset: int) -> list[Paper]:
        rows = self._connection.execute(
            select(papers)
            .where(papers.c.workspace_id == workspace_id)
            # UUIDv7 identifiers sort by creation time: newest first, stable across pages.
            .order_by(papers.c.id.desc())
            .limit(limit)
            .offset(offset)
        )
        return [to_model(Paper, row) for row in rows]

    def find_papers_by_identifiers(
        self, workspace_id: UUID, identifiers: Sequence[PaperIdentifier]
    ) -> set[UUID]:
        if not identifiers:
            return set()
        keys = [(identifier.scheme.value, identifier.value) for identifier in identifiers]
        rows = self._connection.execute(
            select(paper_identifiers.c.paper_id).where(
                paper_identifiers.c.workspace_id == workspace_id,
                tuple_(paper_identifiers.c.scheme, paper_identifiers.c.value).in_(keys),
            )
        )
        return {row.paper_id for row in rows}

    def add_identifiers(self, paper: Paper, identifiers: Sequence[PaperIdentifier]) -> None:
        if not identifiers:
            return
        self._connection.execute(
            upsert(paper_identifiers)
            .values(
                [
                    {
                        "id": new_id(),
                        "tenant_id": paper.tenant_id,
                        "workspace_id": paper.workspace_id,
                        "paper_id": paper.id,
                        "scheme": identifier.scheme.value,
                        "value": identifier.value,
                        "created_by": paper.created_by,
                    }
                    for identifier in identifiers
                ]
            )
            .on_conflict_do_nothing(constraint="uq_paper_identifiers_scheme_value")
        )

    def identifiers_of(self, paper_ids: Collection[UUID]) -> dict[UUID, list[PaperIdentifier]]:
        found: dict[UUID, list[PaperIdentifier]] = defaultdict(list)
        if not paper_ids:
            return found
        rows = self._connection.execute(
            select(
                paper_identifiers.c.paper_id, paper_identifiers.c.scheme, paper_identifiers.c.value
            )
            .where(paper_identifiers.c.paper_id.in_(paper_ids))
            .order_by(paper_identifiers.c.scheme, paper_identifiers.c.value)
        )
        for row in rows:
            found[row.paper_id].append(
                PaperIdentifier(PaperIdentifierScheme(row.scheme), row.value)
            )
        return found

    # -------------------------------------------------------------------- versions
    def add_version(self, version: PaperVersion, primary_asset: DocumentAsset) -> None:
        # The version and its primary asset reference each other. The version goes in first
        # without the pointer; the database checks the pair when the transaction commits.
        values = to_values(version, paper_versions)
        values["primary_asset_id"] = None
        self._connection.execute(insert(paper_versions).values(values))
        self._connection.execute(
            insert(document_assets).values(to_values(primary_asset, document_assets))
        )
        self._connection.execute(
            update(paper_versions)
            .where(paper_versions.c.id == version.id)
            .values(primary_asset_id=primary_asset.id)
        )

    def get_version(self, workspace_id: UUID, version_id: UUID) -> PaperVersion | None:
        row = self._connection.execute(
            select(paper_versions).where(
                paper_versions.c.workspace_id == workspace_id, paper_versions.c.id == version_id
            )
        ).one_or_none()
        return to_model(PaperVersion, row) if row else None

    def find_version_by_hash(self, workspace_id: UUID, content_hash: str) -> PaperVersion | None:
        row = self._connection.execute(
            select(paper_versions).where(
                paper_versions.c.workspace_id == workspace_id,
                paper_versions.c.content_hash == content_hash,
            )
        ).one_or_none()
        return to_model(PaperVersion, row) if row else None

    def list_versions(self, workspace_id: UUID, paper_id: UUID) -> list[PaperVersion]:
        rows = self._connection.execute(
            select(paper_versions)
            .where(
                paper_versions.c.workspace_id == workspace_id,
                paper_versions.c.paper_id == paper_id,
            )
            .order_by(paper_versions.c.id)
        )
        return [to_model(PaperVersion, row) for row in rows]

    def latest_versions(
        self, workspace_id: UUID, paper_ids: Collection[UUID]
    ) -> dict[UUID, PaperVersion]:
        if not paper_ids:
            return {}
        rows = self._connection.execute(
            select(paper_versions)
            .where(
                paper_versions.c.workspace_id == workspace_id,
                paper_versions.c.paper_id.in_(list(paper_ids)),
            )
            .ext(distinct_on(paper_versions.c.paper_id))
            # Versions are listed in the order they were added (time-ordered identifiers).
            .order_by(paper_versions.c.paper_id, paper_versions.c.id.desc())
        )
        return {row.paper_id: to_model(PaperVersion, row) for row in rows}

    def paper_titles(self, workspace_id: UUID, paper_ids: Collection[UUID]) -> dict[UUID, str]:
        if not paper_ids:
            return {}
        rows = self._connection.execute(
            select(papers.c.id, papers.c.title).where(
                papers.c.workspace_id == workspace_id, papers.c.id.in_(list(paper_ids))
            )
        )
        return {row.id: row.title for row in rows}

    def describe_versions(
        self, workspace_id: UUID, version_ids: Collection[UUID]
    ) -> list[tuple[PaperVersion, Paper]]:
        if not version_ids:
            return []
        versions = [
            to_model(PaperVersion, row)
            for row in self._connection.execute(
                select(paper_versions)
                .where(
                    paper_versions.c.workspace_id == workspace_id,
                    paper_versions.c.id.in_(list(version_ids)),
                )
                .order_by(paper_versions.c.id)
            )
        ]
        if not versions:
            return []
        owners = {
            row.id: to_model(Paper, row)
            for row in self._connection.execute(
                select(papers).where(
                    papers.c.workspace_id == workspace_id,
                    papers.c.id.in_({version.paper_id for version in versions}),
                )
            )
        }
        return [(version, owners[version.paper_id]) for version in versions]

    def get_asset(self, workspace_id: UUID, asset_id: UUID) -> DocumentAsset | None:
        row = self._connection.execute(
            select(document_assets).where(
                document_assets.c.workspace_id == workspace_id, document_assets.c.id == asset_id
            )
        ).one_or_none()
        return to_model(DocumentAsset, row) if row else None

    # ------------------------------------------------------------------ parse runs
    def add_parse_run(self, parse_run: ParseRun) -> None:
        self._connection.execute(insert(parse_runs).values(to_values(parse_run, parse_runs)))

    def get_parse_run(self, workspace_id: UUID, parse_run_id: UUID) -> ParseRun | None:
        row = self._connection.execute(
            select(parse_runs).where(
                parse_runs.c.workspace_id == workspace_id, parse_runs.c.id == parse_run_id
            )
        ).one_or_none()
        return to_model(ParseRun, row) if row else None

    def list_parse_runs(self, workspace_id: UUID, paper_version_id: UUID) -> list[ParseRun]:
        rows = self._connection.execute(
            select(parse_runs)
            .where(
                parse_runs.c.workspace_id == workspace_id,
                parse_runs.c.paper_version_id == paper_version_id,
            )
            .order_by(parse_runs.c.id.desc())
        )
        return [to_model(ParseRun, row) for row in rows]

    # ----------------------------------------------------------------------- spans
    def add_span(self, span: EvidenceSpan) -> None:
        self._connection.execute(insert(source_spans).values(to_values(span, source_spans)))

    def get_span(self, workspace_id: UUID, span_id: UUID) -> EvidenceSpan | None:
        return self.get_spans(workspace_id, [span_id]).get(span_id)

    def get_spans(self, workspace_id: UUID, span_ids: Collection[UUID]) -> dict[UUID, EvidenceSpan]:
        if not span_ids:
            return {}
        rows = self._connection.execute(
            select(source_spans).where(
                source_spans.c.workspace_id == workspace_id, source_spans.c.id.in_(span_ids)
            )
        )
        return {row.id: to_model(EvidenceSpan, row) for row in rows}

    def list_spans(
        self, workspace_id: UUID, paper_version_id: UUID, limit: int, offset: int
    ) -> list[EvidenceSpan]:
        rows = self._connection.execute(
            select(source_spans)
            .where(
                source_spans.c.workspace_id == workspace_id,
                source_spans.c.paper_version_id == paper_version_id,
            )
            .order_by(source_spans.c.page_start, source_spans.c.char_start, source_spans.c.id)
            .limit(limit)
            .offset(offset)
        )
        return [to_model(EvidenceSpan, row) for row in rows]

    def add_spans(self, spans: Sequence[EvidenceSpan]) -> None:
        if spans:
            self._connection.execute(
                insert(source_spans), [to_values(span, source_spans) for span in spans]
            )

    # ------------------------------------------------------------ parse structure
    def find_parse_run(
        self, asset_id: UUID, parser_name: str, parser_version: str, config_hash: str | None
    ) -> ParseRun | None:
        statement = select(parse_runs).where(
            parse_runs.c.asset_id == asset_id,
            parse_runs.c.parser_name == parser_name,
            parse_runs.c.parser_version == parser_version,
            parse_runs.c.status == ParseStatus.SUCCEEDED.value,
            parse_runs.c.output_storage_key.is_not(None),
        )
        if config_hash is None:
            statement = statement.where(parse_runs.c.parser_config_hash.is_(None))
        else:
            statement = statement.where(parse_runs.c.parser_config_hash == config_hash)
        row = self._connection.execute(statement.order_by(parse_runs.c.id).limit(1)).first()
        return to_model(ParseRun, row) if row else None

    def add_structure(
        self,
        sections: Sequence[DocumentSection],
        tables: Sequence[DocumentTable],
        figures: Sequence[DocumentFigure],
    ) -> None:
        # Sections are in document order, so a parent is always inserted before its children.
        for table, rows in (
            (document_sections, sections),
            (document_tables, tables),
            (document_figures, figures),
        ):
            if rows:
                self._connection.execute(insert(table), [to_values(row, table) for row in rows])

    def list_sections(self, parse_run_id: UUID) -> list[DocumentSection]:
        rows = self._connection.execute(
            select(document_sections)
            .where(document_sections.c.parse_run_id == parse_run_id)
            .order_by(document_sections.c.ordinal)
        )
        return [to_model(DocumentSection, row) for row in rows]

    def list_tables(self, parse_run_id: UUID) -> list[DocumentTable]:
        rows = self._connection.execute(
            select(document_tables)
            .where(document_tables.c.parse_run_id == parse_run_id)
            .order_by(document_tables.c.id)
        )
        return [to_model(DocumentTable, row) for row in rows]

    def list_figures(self, parse_run_id: UUID) -> list[DocumentFigure]:
        rows = self._connection.execute(
            select(document_figures)
            .where(document_figures.c.parse_run_id == parse_run_id)
            .order_by(document_figures.c.id)
        )
        return [to_model(DocumentFigure, row) for row in rows]

    def get_table(self, workspace_id: UUID, table_id: UUID) -> DocumentTable | None:
        row = self._connection.execute(
            select(document_tables).where(
                document_tables.c.workspace_id == workspace_id, document_tables.c.id == table_id
            )
        ).one_or_none()
        return to_model(DocumentTable, row) if row else None

    # ---------------------------------------------------------------- bibliography
    def update_paper_title(self, paper: Paper, title: str) -> bool:
        changed = self._connection.execute(
            update(papers)
            # Compare-and-set on the title read: a person's edit in the meantime wins.
            .where(papers.c.id == paper.id, papers.c.title == paper.title)
            .values(title=title)
        )
        return changed.rowcount == 1

    def fill_paper_year(self, workspace_id: UUID, paper_id: UUID, year: int) -> bool:
        changed = self._connection.execute(
            update(papers)
            .where(
                papers.c.workspace_id == workspace_id,
                papers.c.id == paper_id,
                papers.c.year.is_(None),
            )
            .values(year=year)
        )
        return changed.rowcount == 1

    def add_authors(
        self, paper_id: UUID, tenant_id: UUID, workspace_id: UUID, names: Sequence[str]
    ) -> int:
        existing = self._connection.execute(
            select(paper_authors.c.id).where(paper_authors.c.paper_id == paper_id).limit(1)
        ).first()
        cleaned = [name.strip()[:300] for name in names if name.strip()]
        if existing is not None or not cleaned:
            return 0
        self._connection.execute(
            insert(paper_authors),
            [
                {
                    "id": new_id(),
                    "tenant_id": tenant_id,
                    "workspace_id": workspace_id,
                    "paper_id": paper_id,
                    "ordinal": ordinal,
                    "name_text": name,
                }
                for ordinal, name in enumerate(cleaned, start=1)
            ],
        )
        return len(cleaned)
