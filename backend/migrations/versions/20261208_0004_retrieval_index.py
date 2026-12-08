"""Retrieval index and answer citations.

Adds two tables:

* ``document_chunks``: the retrieval units cut from a parse run. They are derived from the
  stored parse output and can be rebuilt; the vector index holds only their vectors and
  identifiers.
* ``research_run_citations``: the evidence bundle of an answer, one row per citation.

and makes finished retrieval and research runs immutable, like finished extraction runs, so an
answer and the evidence it was given with can be audited later (Evidence Policy §7).

The column section was generated from app/infrastructure/postgres/tables and is kept verbatim.
Like 0002, this revision keeps its own frozen lists and never imports application code.

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0004'
down_revision: str | Sequence[str] | None = '0003'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TENANT_TABLES = ("document_chunks", "research_run_citations")
# Runs are written while they execute and frozen once they finish.
FROZEN_WHEN_FINISHED = ("retrieval_runs", "research_runs")


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _install_rules() -> None:
    for table in TENANT_TABLES:
        _run(
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) "
            "WITH CHECK (tenant_id = app_current_tenant());"
        )
    _run(
        "CREATE TRIGGER research_run_citations_immutable "
        "BEFORE UPDATE OR DELETE ON research_run_citations "
        "FOR EACH ROW EXECUTE FUNCTION forbid_change();"
    )
    for table in FROZEN_WHEN_FINISHED:
        _run(
            f"CREATE TRIGGER {table}_finished_immutable BEFORE UPDATE ON {table} "
            "FOR EACH ROW WHEN (OLD.status <> 'running') EXECUTE FUNCTION forbid_change();"
            f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change();"
        )


def upgrade() -> None:
    op.create_table('document_chunks',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Uuid(), nullable=True),
    sa.Column('table_id', sa.Uuid(), nullable=True),
    sa.Column('chunker_version', sa.Text(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('chunk_type', sa.Text(), nullable=False),
    sa.Column('section_kind', sa.Text(), nullable=True),
    sa.Column('heading_text', sa.Text(), nullable=True),
    sa.Column('page_start', sa.Integer(), nullable=False),
    sa.Column('page_end', sa.Integer(), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=True),
    sa.Column('char_end', sa.Integer(), nullable=True),
    sa.Column('text', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("chunk_type <> 'table' OR table_id IS NOT NULL", name=op.f('ck_document_chunks_table_has_table')),
    sa.CheckConstraint("chunk_type <> 'text' OR char_start IS NOT NULL", name=op.f('ck_document_chunks_text_has_offsets')),
    sa.CheckConstraint("chunk_type IN ('text', 'table')", name=op.f('ck_document_chunks_chunk_type_valid')),
    sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_document_chunks_content_hash_is_sha256')),
    sa.CheckConstraint("section_kind IN ('abstract', 'introduction', 'related_work', 'method', 'experiments', 'results', 'discussion', 'limitations', 'conclusion', 'appendix', 'references', 'acknowledgements', 'other')", name=op.f('ck_document_chunks_section_kind_valid')),
    sa.CheckConstraint('(char_start IS NULL) = (char_end IS NULL) AND (char_start IS NULL OR (char_start >= 0 AND char_end > char_start))', name=op.f('ck_document_chunks_offsets_valid')),
    sa.CheckConstraint('length(btrim(text)) > 0', name=op.f('ck_document_chunks_text_not_blank')),
    sa.CheckConstraint('ordinal >= 0', name=op.f('ck_document_chunks_ordinal_not_negative')),
    sa.CheckConstraint('page_start >= 1 AND page_end >= page_start', name=op.f('ck_document_chunks_pages_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_document_chunks_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_document_chunks_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_document_chunks_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'section_id'], ['document_sections.tenant_id', 'document_sections.workspace_id', 'document_sections.id'], name='fk_document_chunks_section_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'table_id'], ['document_tables.tenant_id', 'document_tables.workspace_id', 'document_tables.id'], name='fk_document_chunks_table_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_document_chunks_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_document_chunks_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_chunks')),
    sa.UniqueConstraint('parse_run_id', 'chunker_version', 'ordinal', name='uq_document_chunks_position'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_document_chunks_scope')
    )
    op.create_index('ix_document_chunks_paper_version_id', 'document_chunks', ['paper_version_id'], unique=False)
    op.create_index('ix_document_chunks_parse_run_id', 'document_chunks', ['parse_run_id'], unique=False)
    op.create_index('ix_document_chunks_section_id', 'document_chunks', ['section_id'], unique=False)
    op.create_index('ix_document_chunks_table_id', 'document_chunks', ['table_id'], unique=False)
    op.create_table('research_run_citations',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('research_run_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('statement_ordinal', sa.Integer(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('verification_status', sa.Text(), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_research_run_citations_verification_status_valid')),
    sa.CheckConstraint('statement_ordinal >= 0 AND ordinal >= 0', name=op.f('ck_research_run_citations_ordinals_not_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_research_run_citations_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_research_run_citations_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'research_run_id'], ['research_runs.tenant_id', 'research_runs.workspace_id', 'research_runs.project_id', 'research_runs.id'], name='fk_research_run_citations_research_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_research_run_citations_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_research_run_citations_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_research_run_citations_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_research_run_citations')),
    sa.UniqueConstraint('research_run_id', 'statement_ordinal', 'ordinal', name='uq_research_run_citations_position'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_research_run_citations_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_research_run_citations_project_scope')
    )
    op.create_index('ix_research_run_citations_evidence_span_id', 'research_run_citations', ['evidence_span_id'], unique=False)
    op.create_index('ix_research_run_citations_project_id', 'research_run_citations', ['project_id'], unique=False)
    op.create_index('ix_research_run_citations_research_run_id', 'research_run_citations', ['research_run_id'], unique=False)
    _install_rules()


def downgrade() -> None:
    for table in FROZEN_WHEN_FINISHED:
        _run(
            f"DROP TRIGGER IF EXISTS {table}_no_delete ON {table};"
            f"DROP TRIGGER IF EXISTS {table}_finished_immutable ON {table};"
        )
    op.drop_index('ix_research_run_citations_research_run_id', table_name='research_run_citations')
    op.drop_index('ix_research_run_citations_project_id', table_name='research_run_citations')
    op.drop_index('ix_research_run_citations_evidence_span_id', table_name='research_run_citations')
    op.drop_table('research_run_citations')
    op.drop_index('ix_document_chunks_table_id', table_name='document_chunks')
    op.drop_index('ix_document_chunks_section_id', table_name='document_chunks')
    op.drop_index('ix_document_chunks_parse_run_id', table_name='document_chunks')
    op.drop_index('ix_document_chunks_paper_version_id', table_name='document_chunks')
    op.drop_table('document_chunks')
