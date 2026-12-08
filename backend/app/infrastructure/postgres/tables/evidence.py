"""Evidence spans and human annotations on them (ontology §3.3)."""

from sqlalchemy import CheckConstraint, Column, ForeignKeyConstraint, Integer, Numeric, Text

from app.domain.vocabulary import (
    EvidenceRole,
    SpanKind,
    VerificationStatus,
    VerifierKind,
)
from app.infrastructure.postgres.schema import (
    Item,
    Scope,
    define,
    enum_column,
    jsonb,
    ref,
    sha256_column,
    timestamp,
    uq,
)

source_spans = define(
    "source_spans",
    Scope.WORKSPACE,
    ref("paper_version_id", "paper_versions"),
    ref("asset_id", "document_assets"),
    ref("parse_run_id", "parse_runs"),
    enum_column("span_kind", SpanKind),
    ref("section_id", "document_sections", nullable=True),
    Column("page_start", Integer, nullable=False),
    Column("page_end", Integer, nullable=False),
    Column("char_start", Integer),
    Column("char_end", Integer),
    ref("table_id", "document_tables", nullable=True),
    jsonb("cell_refs"),
    jsonb("bounding_boxes", default="[]"),
    Column("exact_text", Text, nullable=False),
    Column("normalized_text", Text, nullable=False),
    sha256_column("content_hash"),
    # The parse run must belong to the asset, and the asset to the paper version (rule R2).
    ForeignKeyConstraint(
        ["tenant_id", "workspace_id", "paper_version_id", "asset_id", "parse_run_id"],
        [
            "parse_runs.tenant_id",
            "parse_runs.workspace_id",
            "parse_runs.paper_version_id",
            "parse_runs.asset_id",
            "parse_runs.id",
        ],
        name="fk_source_spans_locator",
    ),
    CheckConstraint("page_start >= 1 AND page_end >= page_start", name="pages_valid"),
    CheckConstraint(
        "(char_start IS NULL) = (char_end IS NULL) "
        "AND (char_start IS NULL OR (char_start >= 0 AND char_end > char_start))",
        name="offsets_valid",
    ),
    CheckConstraint(
        "span_kind NOT IN ('text', 'figure_caption') OR char_start IS NOT NULL",
        name="text_span_has_offsets",
    ),
    CheckConstraint(
        "span_kind NOT IN ('table_cell', 'table_region') "
        "OR (table_id IS NOT NULL AND cell_refs IS NOT NULL)",
        name="table_span_has_cells",
    ),
    CheckConstraint("length(exact_text) > 0", name="exact_text_not_empty"),
    CheckConstraint(
        "content_hash = encode(sha256(convert_to(normalized_text, 'UTF8')), 'hex')",
        name="content_hash_matches_text",
    ),
)

evidence_annotations = define(
    "evidence_annotations",
    Scope.WORKSPACE,
    ref("evidence_span_id", "source_spans"),
    # Annotations made while working in a project stay with that project (OQ-2).
    ref("project_id", "projects", nullable=True),
    Column("note", Text, nullable=False),
)


def evidence_link(
    owner_column: str, owner_table: str, scope: Scope = Scope.WORKSPACE
) -> list[Item]:
    """Columns shared by every table that links an item to an evidence span."""
    return [
        ref(owner_column, owner_table, scope),
        ref("evidence_span_id", "source_spans"),
        *enum_column("evidence_role", EvidenceRole),
        *enum_column(
            "verification_status", VerificationStatus, default=VerificationStatus.UNVERIFIED
        ),
        # Per-layer outcome (V1-V4), reason codes and timestamps.
        jsonb("verification_details", default="{}"),
        *enum_column("verifier_kind", VerifierKind, nullable=True),
        Column("verifier_id", Text),
        Column("verifier_version", Text),
        # What the verifier measured. Never a probability that the item is true (invariant I11).
        Column("verifier_score", Numeric),
        timestamp("checked_at"),
        uq(owner_column, "evidence_span_id", "evidence_role", key="link"),
        CheckConstraint(
            "verification_status = 'unverified' "
            "OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)",
            name="verified_has_verifier",
        ),
        CheckConstraint(
            "verification_status NOT IN ('human_confirmed', 'human_rejected') "
            "OR verifier_kind = 'human'",
            name="human_outcome_has_human_verifier",
        ),
    ]
