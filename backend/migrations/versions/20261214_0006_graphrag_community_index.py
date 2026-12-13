"""GraphRAG community index.

Adds three tables, derived from the knowledge graph projection and rebuildable (ADR-013):

* ``graphrag_indexes``: one row per build, with its configuration, versions, input
  fingerprint, counts and model usage. At most one build per workspace is current, and at most
  one is requested or running.
* ``graphrag_communities``: the communities of a build at each level, with their reports.
  Findings name the relationships, citations and evidence spans they were read from.
* ``graphrag_community_members``: the papers and entities in each community.

Communities and members are written once with their build and never changed; they are
deleted with old builds. Every table is protected by the tenant isolation policy.

The column section was generated from app/infrastructure/postgres/tables and is kept verbatim.
Like 0002, this revision keeps its own frozen lists and never imports application code.

Revision ID: 0006
Revises: 0005
Create Date: 2026-12-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0006'
down_revision: str | Sequence[str] | None = '0005'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


TENANT_TABLES = ("graphrag_indexes", "graphrag_communities", "graphrag_community_members")
WRITTEN_ONCE = ("graphrag_communities", "graphrag_community_members")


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
        "CREATE TRIGGER graphrag_indexes_touch BEFORE UPDATE ON graphrag_indexes "
        "FOR EACH ROW EXECUTE FUNCTION touch_row();"
    )
    for table in WRITTEN_ONCE:
        _run(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change();"
        )


def upgrade() -> None:
    op.create_table('graphrag_indexes',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'requested'"), nullable=False),
    sa.Column('projection_version_id', sa.Uuid(), nullable=True),
    sa.Column('configuration', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('versions', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('input_fingerprint', sa.Text(), nullable=True),
    sa.Column('counts', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('usage', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('error', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('stale_since', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("(status = 'failed') = (error IS NOT NULL)", name=op.f('ck_graphrag_indexes_failed_has_error')),
    sa.CheckConstraint("input_fingerprint IS NULL OR input_fingerprint ~ '^[0-9a-f]{64}$'", name=op.f('ck_graphrag_indexes_input_fingerprint_is_sha256')),
    sa.CheckConstraint("status IN ('requested', 'building', 'current', 'superseded', 'skipped', 'failed')", name=op.f('ck_graphrag_indexes_status_valid')),
    sa.CheckConstraint("status NOT IN ('current', 'superseded', 'skipped') OR input_fingerprint IS NOT NULL", name=op.f('ck_graphrag_indexes_finished_has_fingerprint')),
    sa.CheckConstraint('version >= 1', name=op.f('ck_graphrag_indexes_version_positive')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_graphrag_indexes_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'projection_version_id'], ['projection_versions.tenant_id', 'projection_versions.workspace_id', 'projection_versions.id'], name='fk_graphrag_indexes_projection_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_graphrag_indexes_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_graphrag_indexes_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_graphrag_indexes')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_graphrag_indexes_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'version', name='uq_graphrag_indexes_version')
    )
    op.create_index('ix_graphrag_indexes_projection_version_id', 'graphrag_indexes', ['projection_version_id'], unique=False)
    op.create_index('uq_graphrag_indexes_active', 'graphrag_indexes', ['tenant_id', 'workspace_id'], unique=True, postgresql_where=sa.text("status IN ('requested', 'building')"))
    op.create_index('uq_graphrag_indexes_current', 'graphrag_indexes', ['tenant_id', 'workspace_id'], unique=True, postgresql_where=sa.text("status = 'current'"))
    op.create_table('graphrag_communities',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('index_id', sa.Uuid(), nullable=False),
    sa.Column('level', sa.Integer(), nullable=False),
    sa.Column('parent_id', sa.Uuid(), nullable=True),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('summary', sa.Text(), nullable=False),
    sa.Column('findings', postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('report_kind', sa.Text(), nullable=False),
    sa.Column('paper_count', sa.Integer(), nullable=False),
    sa.Column('entity_count', sa.Integer(), nullable=False),
    sa.Column('weight', sa.Double(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("jsonb_typeof(findings) = 'array'", name=op.f('ck_graphrag_communities_findings_is_array')),
    sa.CheckConstraint("report_kind IN ('extractive', 'model')", name=op.f('ck_graphrag_communities_report_kind_valid')),
    sa.CheckConstraint('length(btrim(title)) > 0', name=op.f('ck_graphrag_communities_title_not_blank')),
    sa.CheckConstraint('level >= 0 AND ordinal >= 0', name=op.f('ck_graphrag_communities_position_not_negative')),
    sa.CheckConstraint('paper_count >= 0 AND entity_count >= 0', name=op.f('ck_graphrag_communities_counts_not_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_graphrag_communities_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'index_id'], ['graphrag_indexes.tenant_id', 'graphrag_indexes.workspace_id', 'graphrag_indexes.id'], name='fk_graphrag_communities_index_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parent_id'], ['graphrag_communities.tenant_id', 'graphrag_communities.workspace_id', 'graphrag_communities.id'], name='fk_graphrag_communities_parent_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_graphrag_communities_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_graphrag_communities_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_graphrag_communities')),
    sa.UniqueConstraint('index_id', 'level', 'ordinal', name='uq_graphrag_communities_position'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_graphrag_communities_scope')
    )
    op.create_index('ix_graphrag_communities_index_id', 'graphrag_communities', ['index_id'], unique=False)
    op.create_index('ix_graphrag_communities_parent_id', 'graphrag_communities', ['parent_id'], unique=False)
    op.create_table('graphrag_community_members',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('index_id', sa.Uuid(), nullable=False),
    sa.Column('community_id', sa.Uuid(), nullable=False),
    sa.Column('node_type', sa.Text(), nullable=False),
    sa.Column('canonical_id', sa.Uuid(), nullable=False),
    sa.Column('label', sa.Text(), nullable=False),
    sa.Column('entity_type', sa.Text(), nullable=True),
    sa.Column('weight', sa.Double(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("node_type IN ('paper', 'entity')", name=op.f('ck_graphrag_community_members_node_type_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_graphrag_community_members_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'community_id'], ['graphrag_communities.tenant_id', 'graphrag_communities.workspace_id', 'graphrag_communities.id'], name='fk_graphrag_community_members_community_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'index_id'], ['graphrag_indexes.tenant_id', 'graphrag_indexes.workspace_id', 'graphrag_indexes.id'], name='fk_graphrag_community_members_index_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_graphrag_community_members_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_graphrag_community_members_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_graphrag_community_members')),
    sa.UniqueConstraint('community_id', 'node_type', 'canonical_id', name='uq_graphrag_community_members_member'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_graphrag_community_members_scope')
    )
    op.create_index('ix_graphrag_community_members_community_id', 'graphrag_community_members', ['community_id'], unique=False)
    op.create_index('ix_graphrag_community_members_index_id', 'graphrag_community_members', ['index_id'], unique=False)
    op.create_index('ix_graphrag_community_members_node', 'graphrag_community_members', ['index_id', 'node_type', 'canonical_id'], unique=False)
    _install_rules()


def downgrade() -> None:
    for table in WRITTEN_ONCE:
        _run(f"DROP TRIGGER IF EXISTS {table}_immutable ON {table};")
    _run("DROP TRIGGER IF EXISTS graphrag_indexes_touch ON graphrag_indexes;")
    op.drop_index('ix_graphrag_community_members_node', table_name='graphrag_community_members')
    op.drop_index('ix_graphrag_community_members_index_id', table_name='graphrag_community_members')
    op.drop_index('ix_graphrag_community_members_community_id', table_name='graphrag_community_members')
    op.drop_table('graphrag_community_members')
    op.drop_index('ix_graphrag_communities_parent_id', table_name='graphrag_communities')
    op.drop_index('ix_graphrag_communities_index_id', table_name='graphrag_communities')
    op.drop_table('graphrag_communities')
    op.drop_index('uq_graphrag_indexes_current', table_name='graphrag_indexes', postgresql_where=sa.text("status = 'current'"))
    op.drop_index('uq_graphrag_indexes_active', table_name='graphrag_indexes', postgresql_where=sa.text("status IN ('requested', 'building')"))
    op.drop_index('ix_graphrag_indexes_projection_version_id', table_name='graphrag_indexes')
    op.drop_table('graphrag_indexes')
