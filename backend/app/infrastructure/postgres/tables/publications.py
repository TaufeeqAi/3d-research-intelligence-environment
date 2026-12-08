"""Publications, versions, stored assets, parse output and citations (ontology §3.2, §3.7)."""

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    Column,
    Date,
    ForeignKeyConstraint,
    Integer,
    Text,
    text,
)

from app.domain.vocabulary import (
    AccessBasis,
    AssetKind,
    PaperIdentifierScheme,
    ParseStatus,
    PublicationType,
    RetractionStatus,
    SectionKind,
    VersionKind,
    VersionSource,
)
from app.infrastructure.postgres.schema import (
    SELF,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    sha256_column,
    timestamp,
    uq,
)

papers = define(
    "papers",
    Scope.WORKSPACE,
    Column("title", Text, nullable=False),
    enum_column("publication_type", PublicationType, default=PublicationType.OTHER),
    Column("venue", Text),
    Column("year", Integer),
    enum_column("retraction_status", RetractionStatus, default=RetractionStatus.NONE),
    Column("license", Text),
    enum_column("access_basis", AccessBasis, default=AccessBasis.UNKNOWN),
    Column("redistribution_allowed", Boolean, nullable=False, server_default=text("false")),
    CheckConstraint("length(btrim(title)) > 0", name="title_not_blank"),
    CheckConstraint("year IS NULL OR year BETWEEN 1900 AND 2200", name="year_plausible"),
    mutable=True,
)

paper_identifiers = define(
    "paper_identifiers",
    Scope.WORKSPACE,
    ref("paper_id", "papers"),
    enum_column("scheme", PaperIdentifierScheme),
    Column("value", Text, nullable=False),
    # One identifier names one paper in a workspace; registration is idempotent on this key.
    uq("tenant_id", "workspace_id", "scheme", "value", key="scheme_value"),
    CheckConstraint("length(btrim(value)) > 0", name="value_not_blank"),
)

paper_authors = define(
    "paper_authors",
    Scope.WORKSPACE,
    ref("paper_id", "papers"),
    Column("ordinal", Integer, nullable=False),
    Column("name_text", Text, nullable=False),
    ref("researcher_entity_id", "entities", nullable=True),
    uq("paper_id", "ordinal"),
)

paper_institutions = define(
    "paper_institutions",
    Scope.WORKSPACE,
    ref("paper_id", "papers"),
    ref("paper_author_id", "paper_authors", nullable=True),
    Column("name_text", Text, nullable=False),
    ref("institution_entity_id", "entities", nullable=True),
)

paper_versions = define(
    "paper_versions",
    Scope.WORKSPACE,
    ref("paper_id", "papers"),
    Column("version_label", Text, nullable=False),
    enum_column("version_kind", VersionKind, default=VersionKind.UNKNOWN),
    enum_column("source", VersionSource),
    Column("released_at", Date),
    ref("supersedes_version_id", SELF, nullable=True),
    # Set in the same transaction that inserts the asset; checked at commit and then frozen.
    ref("primary_asset_id", "document_assets", nullable=True, use_alter=True),
    sha256_column("content_hash"),
    # Same bytes in the same workspace are the same version (ontology §3.2).
    uq("tenant_id", "workspace_id", "content_hash", key="content_hash"),
)

document_assets = define(
    "document_assets",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    enum_column("asset_kind", AssetKind),
    Column("storage_key", Text, nullable=False),
    sha256_column("sha256"),
    Column("byte_size", BigInteger, nullable=False),
    Column("media_type", Text, nullable=False),
    Column("page_count", Integer),
    Column("origin_url", Text),
    uq("tenant_id", "storage_key", key="storage_key"),
    # Lets parse runs and spans prove that an asset belongs to a paper version (locator rule R2).
    uq("tenant_id", "workspace_id", "paper_version_id", "id", key="version_scope"),
    CheckConstraint("byte_size > 0", name="byte_size_positive"),
    CheckConstraint("page_count IS NULL OR page_count > 0", name="page_count_positive"),
)

parse_runs = define(
    "parse_runs",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    ref("asset_id", "document_assets"),
    Column("parser_name", Text, nullable=False),
    Column("parser_version", Text, nullable=False),
    sha256_column("parser_config_hash", nullable=True),
    Column("output_storage_key", Text),
    sha256_column("output_hash", nullable=True),
    enum_column("status", ParseStatus),
    Column(
        "page_coordinate_system",
        Text,
        nullable=False,
        server_default=text("'pdf_points_origin_top_left'"),
    ),
    timestamp("started_at"),
    timestamp("finished_at"),
    Column("page_count", Integer),
    ForeignKeyConstraint(
        ["tenant_id", "workspace_id", "paper_version_id", "asset_id"],
        [
            "document_assets.tenant_id",
            "document_assets.workspace_id",
            "document_assets.paper_version_id",
            "document_assets.id",
        ],
        name="fk_parse_runs_asset_of_version",
    ),
    uq("tenant_id", "workspace_id", "paper_version_id", "asset_id", "id", key="locator_scope"),
    CheckConstraint("page_count IS NULL OR page_count > 0", name="page_count_positive"),
)

document_sections = define(
    "document_sections",
    Scope.WORKSPACE,
    ref("parse_run_id", "parse_runs"),
    ref("parent_section_id", SELF, nullable=True),
    Column("ordinal", Integer, nullable=False),
    Column("heading_text", Text),
    Column("level", Integer, nullable=False, server_default=text("1")),
    enum_column("section_kind", SectionKind, default=SectionKind.OTHER),
    Column("page_start", Integer),
    Column("page_end", Integer),
    uq("parse_run_id", "ordinal"),
)

document_tables = define(
    "document_tables",
    Scope.WORKSPACE,
    ref("parse_run_id", "parse_runs"),
    ref("section_id", "document_sections", nullable=True),
    Column("label", Text),
    Column("caption_text", Text),
    Column("page", Integer),
    jsonb("bounding_box"),
    # Cells: row, column, row_span, col_span, text, header_path, parsed_number.
    jsonb("cells", default="[]"),
)

document_figures = define(
    "document_figures",
    Scope.WORKSPACE,
    ref("parse_run_id", "parse_runs"),
    ref("section_id", "document_sections", nullable=True),
    Column("label", Text),
    Column("caption_text", Text),
    Column("page", Integer),
    jsonb("bounding_box"),
)

paper_citations = define(
    "paper_citations",
    Scope.WORKSPACE,
    ref("citing_paper_version_id", "paper_versions"),
    Column("ordinal", Integer),
    Column("raw_reference_text", Text, nullable=False),
    jsonb("parsed_reference"),
    ref("resolved_paper_id", "papers", nullable=True),
    ref("reference_entry_span_id", "source_spans", nullable=True),
    # The entry's label as printed ("[3]", "3."), used to find where the text cites it.
    Column("label", Text),
    # How the cited paper was found in the workspace: {"by": "doi" | "arxiv_id" | "title", ...}.
    # A citation is resolved again when a matching paper arrives later.
    jsonb("resolution"),
    # The reference reader that produced the row (e.g. "references-1").
    Column("derivation", Text),
    CheckConstraint("ordinal IS NULL OR ordinal >= 1", name="ordinal_positive"),
    CheckConstraint(
        "(resolved_paper_id IS NULL) = (resolution IS NULL)", name="resolved_has_resolution"
    ),
    uq("citing_paper_version_id", "ordinal", key="position"),
    mutable=True,
)

paper_citation_mentions = define(
    "paper_citation_mentions",
    Scope.WORKSPACE,
    ref("citation_id", "paper_citations"),
    ref("evidence_span_id", "source_spans"),
    uq("citation_id", "evidence_span_id"),
)
