"""Knowledge graph projection, derived relationships and citations.

* ``kg_nodes`` and ``kg_edges`` gain the paper each row belongs to, so a project traverses only
  its own papers. Edges may now also restate a canonical record (a paper version, experiment,
  result or entity mention) with a structural predicate; such an edge has no basis and no
  review status, because it states nothing scientific. Every edge still names exactly one
  canonical source (invariant I7).
* ``relationships`` record the paper version they were derived from and the rule that derived
  them. A unique index makes deriving the same run again write nothing.
* ``paper_citations`` record the entry label, how the cited paper was resolved and the reader
  that produced them, and become mutable so a citation can be resolved when the cited paper
  arrives later.

The column section was generated from app/infrastructure/postgres/tables and adjusted by hand
for the checks and triggers autogenerate does not see. Like 0002, this revision keeps its own
frozen lists and never imports application code.

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-09
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


PREDICATES_BEFORE = (
    "'CITES', 'AUTHORED_BY', 'AFFILIATED_WITH', 'PROPOSES', 'EXTENDS', 'VARIANT_OF', "
    "'USES_DATASET', 'EVALUATES_ON_TASK', 'MEASURED_WITH', 'COMPARES_AGAINST', 'REPORTS', "
    "'INTRODUCES_DATASET', 'INTRODUCES_METRIC', 'RELATED_TO'"
)
STRUCTURAL = "'HAS_VERSION', 'HAS_EXPERIMENT', 'HAS_RESULT', 'RESULT_FOR', 'MENTIONS'"
RELATIONSHIP_COLUMNS_BEFORE = (
    "'subject_type', 'subject_id', 'predicate', 'object_type', 'object_id', 'basis', "
    "'extraction_run_id', 'origin'"
)
RELATIONSHIP_COLUMNS_AFTER = RELATIONSHIP_COLUMNS_BEFORE + ", 'paper_version_id', 'derivation'"


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _immutable_relationship_columns(columns: str) -> None:
    _run(
        "DROP TRIGGER relationships_immutable_columns ON relationships;"
        "CREATE TRIGGER relationships_immutable_columns BEFORE UPDATE ON relationships "
        f"FOR EACH ROW EXECUTE FUNCTION forbid_column_change({columns});"
    )


def upgrade() -> None:
    # A projection is rebuilt from canonical records, so its rows are not migrated.
    _run("DELETE FROM kg_edges; DELETE FROM kg_nodes;")

    op.add_column("kg_edges", sa.Column("record_type", sa.Text(), nullable=True))
    op.add_column("kg_edges", sa.Column("record_id", sa.Uuid(), nullable=True))
    op.add_column("kg_edges", sa.Column("paper_id", sa.Uuid(), nullable=True))
    op.add_column(
        "kg_edges",
        sa.Column(
            "qualifiers",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.alter_column("kg_edges", "basis", existing_type=sa.TEXT(), nullable=True)
    op.alter_column("kg_edges", "review_status", existing_type=sa.TEXT(), nullable=True)
    op.create_index("ix_kg_edges_paper_id", "kg_edges", ["paper_id"], unique=False)
    op.create_index(
        "ix_kg_edges_version_source",
        "kg_edges",
        ["projection_version_id", "source_node_id"],
        unique=False,
    )
    op.create_index(
        "ix_kg_edges_version_target",
        "kg_edges",
        ["projection_version_id", "target_node_id"],
        unique=False,
    )
    op.create_foreign_key(
        "fk_kg_edges_paper_id",
        "kg_edges",
        "papers",
        ["tenant_id", "workspace_id", "paper_id"],
        ["tenant_id", "workspace_id", "id"],
    )
    op.drop_constraint(op.f("ck_kg_edges_predicate_valid"), "kg_edges", type_="check")
    op.create_check_constraint(
        op.f("ck_kg_edges_predicate_valid"),
        "kg_edges",
        f"predicate IN ({PREDICATES_BEFORE}) OR predicate IN ({STRUCTURAL})",
    )
    op.drop_constraint(op.f("ck_kg_edges_one_canonical_source"), "kg_edges", type_="check")
    op.create_check_constraint(
        op.f("ck_kg_edges_one_canonical_source"),
        "kg_edges",
        "num_nonnulls(relationship_id, citation_id, record_id) = 1",
    )
    op.create_check_constraint(
        op.f("ck_kg_edges_record_type_valid"),
        "kg_edges",
        "record_type IN ('paper_version', 'experiment', 'result', 'entity_mention')",
    )
    op.create_check_constraint(
        op.f("ck_kg_edges_record_has_type"),
        "kg_edges",
        "(record_type IS NULL) = (record_id IS NULL)",
    )
    op.create_check_constraint(
        op.f("ck_kg_edges_statement_has_status"),
        "kg_edges",
        "(record_id IS NULL) = (basis IS NOT NULL AND review_status IS NOT NULL)",
    )

    op.add_column("kg_nodes", sa.Column("paper_id", sa.Uuid(), nullable=True))
    op.create_index("ix_kg_nodes_paper_id", "kg_nodes", ["paper_id"], unique=False)
    op.create_foreign_key(
        "fk_kg_nodes_paper_id",
        "kg_nodes",
        "papers",
        ["tenant_id", "workspace_id", "paper_id"],
        ["tenant_id", "workspace_id", "id"],
    )

    op.add_column("paper_citations", sa.Column("label", sa.Text(), nullable=True))
    op.add_column(
        "paper_citations",
        sa.Column("resolution", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column("paper_citations", sa.Column("derivation", sa.Text(), nullable=True))
    op.add_column(
        "paper_citations",
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )
    op.add_column(
        "paper_citations",
        sa.Column("row_version", sa.Integer(), server_default=sa.text("1"), nullable=False),
    )
    op.create_unique_constraint(
        "uq_paper_citations_position", "paper_citations", ["citing_paper_version_id", "ordinal"]
    )
    op.create_check_constraint(
        op.f("ck_paper_citations_ordinal_positive"),
        "paper_citations",
        "ordinal IS NULL OR ordinal >= 1",
    )
    op.create_check_constraint(
        op.f("ck_paper_citations_resolved_has_resolution"),
        "paper_citations",
        "(resolved_paper_id IS NULL) = (resolution IS NULL)",
    )
    _run(
        "CREATE TRIGGER paper_citations_touch BEFORE UPDATE ON paper_citations "
        "FOR EACH ROW EXECUTE FUNCTION touch_row();"
    )

    op.add_column("relationships", sa.Column("paper_version_id", sa.Uuid(), nullable=True))
    op.add_column("relationships", sa.Column("derivation", sa.Text(), nullable=True))
    op.create_index(
        "ix_relationships_paper_version_id", "relationships", ["paper_version_id"], unique=False
    )
    op.create_index(
        "uq_relationships_derived",
        "relationships",
        ["tenant_id", "workspace_id", "extraction_run_id", "derivation", "subject_id", "object_id"],
        unique=True,
        postgresql_where=sa.text("derivation IS NOT NULL"),
    )
    op.create_foreign_key(
        "fk_relationships_paper_version_id",
        "relationships",
        "paper_versions",
        ["tenant_id", "workspace_id", "paper_version_id"],
        ["tenant_id", "workspace_id", "id"],
    )
    op.create_check_constraint(
        op.f("ck_relationships_derived_not_human"),
        "relationships",
        "derivation IS NULL OR origin <> 'human_created'",
    )
    _immutable_relationship_columns(RELATIONSHIP_COLUMNS_AFTER)


def downgrade() -> None:
    _run("DELETE FROM kg_edges; DELETE FROM kg_nodes;")
    _immutable_relationship_columns(RELATIONSHIP_COLUMNS_BEFORE)
    op.drop_constraint(op.f("ck_relationships_derived_not_human"), "relationships", type_="check")
    op.drop_constraint("fk_relationships_paper_version_id", "relationships", type_="foreignkey")
    op.drop_index(
        "uq_relationships_derived",
        table_name="relationships",
        postgresql_where=sa.text("derivation IS NOT NULL"),
    )
    op.drop_index("ix_relationships_paper_version_id", table_name="relationships")
    op.drop_column("relationships", "derivation")
    op.drop_column("relationships", "paper_version_id")

    _run("DROP TRIGGER paper_citations_touch ON paper_citations;")
    op.drop_constraint(
        op.f("ck_paper_citations_resolved_has_resolution"), "paper_citations", type_="check"
    )
    op.drop_constraint(
        op.f("ck_paper_citations_ordinal_positive"), "paper_citations", type_="check"
    )
    op.drop_constraint("uq_paper_citations_position", "paper_citations", type_="unique")
    op.drop_column("paper_citations", "row_version")
    op.drop_column("paper_citations", "updated_at")
    op.drop_column("paper_citations", "derivation")
    op.drop_column("paper_citations", "resolution")
    op.drop_column("paper_citations", "label")

    op.drop_constraint("fk_kg_nodes_paper_id", "kg_nodes", type_="foreignkey")
    op.drop_index("ix_kg_nodes_paper_id", table_name="kg_nodes")
    op.drop_column("kg_nodes", "paper_id")

    op.drop_constraint(op.f("ck_kg_edges_statement_has_status"), "kg_edges", type_="check")
    op.drop_constraint(op.f("ck_kg_edges_record_has_type"), "kg_edges", type_="check")
    op.drop_constraint(op.f("ck_kg_edges_record_type_valid"), "kg_edges", type_="check")
    op.drop_constraint(op.f("ck_kg_edges_one_canonical_source"), "kg_edges", type_="check")
    op.create_check_constraint(
        op.f("ck_kg_edges_one_canonical_source"),
        "kg_edges",
        "num_nonnulls(relationship_id, citation_id) = 1",
    )
    op.drop_constraint(op.f("ck_kg_edges_predicate_valid"), "kg_edges", type_="check")
    op.create_check_constraint(
        op.f("ck_kg_edges_predicate_valid"), "kg_edges", f"predicate IN ({PREDICATES_BEFORE})"
    )
    op.drop_constraint("fk_kg_edges_paper_id", "kg_edges", type_="foreignkey")
    op.drop_index("ix_kg_edges_version_target", table_name="kg_edges")
    op.drop_index("ix_kg_edges_version_source", table_name="kg_edges")
    op.drop_index("ix_kg_edges_paper_id", table_name="kg_edges")
    op.alter_column("kg_edges", "review_status", existing_type=sa.TEXT(), nullable=False)
    op.alter_column("kg_edges", "basis", existing_type=sa.TEXT(), nullable=False)
    op.drop_column("kg_edges", "qualifiers")
    op.drop_column("kg_edges", "paper_id")
    op.drop_column("kg_edges", "record_id")
    op.drop_column("kg_edges", "record_type")
