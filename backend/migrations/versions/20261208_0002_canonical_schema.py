"""Canonical scientific schema.

Creates every table of docs/research/scientific-ontology.md §8, then installs what table
definitions cannot express: row-level security for tenant isolation, immutability triggers and
the deferred checks behind invariants I1, I3, I4, I5 and I8.

The table section was generated from app/infrastructure/postgres/tables and is kept verbatim.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-08
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0002'
down_revision: str | Sequence[str] | None = '0001'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table('model_registry',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('model_name', sa.Text(), nullable=False),
    sa.Column('model_version', sa.Text(), nullable=False),
    sa.Column('purpose', sa.Text(), nullable=False),
    sa.Column('configuration', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_model_registry')),
    sa.UniqueConstraint('provider', 'model_name', 'model_version', name='uq_model_registry_identity')
    )
    op.create_table('prompt_registry',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('version', sa.Text(), nullable=False),
    sa.Column('template', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_prompt_registry_content_hash_is_sha256')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_prompt_registry')),
    sa.UniqueConstraint('name', 'version', name='uq_prompt_registry_name_version')
    )
    op.create_table('schema_registry',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('version', sa.Text(), nullable=False),
    sa.Column('json_schema', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_schema_registry_content_hash_is_sha256')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_schema_registry')),
    sa.UniqueConstraint('name', 'version', name='uq_schema_registry_name_version')
    )
    op.create_table('tenants',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('slug', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
    sa.Column('data_region', sa.Text(), server_default=sa.text("'default'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.CheckConstraint("slug ~ '^[a-z0-9][a-z0-9-]{1,62}$'", name=op.f('ck_tenants_slug_format')),
    sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name=op.f('ck_tenants_status_valid')),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_tenants')),
    sa.UniqueConstraint('slug', name='uq_tenants_slug')
    )
    op.create_table('users',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('issuer', sa.Text(), nullable=False),
    sa.Column('external_subject', sa.Text(), nullable=False),
    sa.Column('display_name', sa.Text(), nullable=False),
    sa.Column('email', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name=op.f('ck_users_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_users_created_by'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_users_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_users')),
    sa.UniqueConstraint('issuer', 'external_subject', name='uq_users_issuer_external_subject'),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_users_scope')
    )
    op.create_table('audit_events',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=True),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('actor_kind', sa.Text(), nullable=False),
    sa.Column('actor_id', sa.Uuid(), nullable=True),
    sa.Column('action', sa.Text(), nullable=False),
    sa.Column('object_type', sa.Text(), nullable=False),
    sa.Column('object_id', sa.Uuid(), nullable=True),
    sa.Column('request_id', sa.Text(), nullable=True),
    sa.Column('before_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('after_summary', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("(actor_kind = 'user') = (actor_id IS NOT NULL)", name=op.f('ck_audit_events_user_actor_has_id')),
    sa.CheckConstraint("actor_kind IN ('user', 'system')", name=op.f('ck_audit_events_actor_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'actor_id'], ['users.tenant_id', 'users.id'], name='fk_audit_events_actor_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_audit_events_created_by'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_audit_events_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_audit_events')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_audit_events_scope')
    )
    op.create_index('ix_audit_events_actor_id', 'audit_events', ['actor_id'], unique=False)
    op.create_index('ix_audit_events_created_at', 'audit_events', ['tenant_id', 'created_at'], unique=False)
    op.create_index('ix_audit_events_object', 'audit_events', ['tenant_id', 'object_type', 'object_id'], unique=False)
    op.create_table('evaluation_runs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('suite', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'running'"), nullable=False),
    sa.Column('configuration', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('inputs', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('outputs', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('versions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('error', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'cancelled')", name=op.f('ck_evaluation_runs_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_evaluation_runs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_evaluation_runs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_evaluation_runs')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_evaluation_runs_scope')
    )
    op.create_table('organizations',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_organizations_created_by'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_organizations_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_organizations')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_organizations_scope'),
    sa.UniqueConstraint('tenant_id', 'name', name='uq_organizations_tenant_id_name')
    )
    op.create_table('outbox_events',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=True),
    sa.Column('event_type', sa.Text(), nullable=False),
    sa.Column('aggregate_type', sa.Text(), nullable=False),
    sa.Column('aggregate_id', sa.Uuid(), nullable=False),
    sa.Column('payload', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('processed_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('attempts', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('last_error', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_outbox_events_created_by'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_outbox_events_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_outbox_events')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_outbox_events_scope')
    )
    op.create_index('ix_outbox_events_pending', 'outbox_events', ['created_at'], unique=False, postgresql_where=sa.text('processed_at IS NULL'))
    op.create_table('memberships',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('role', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("role IN ('org_admin', 'workspace_owner', 'researcher', 'reviewer', 'viewer', 'system_operator')", name=op.f('ck_memberships_role_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_memberships_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'organization_id'], ['organizations.tenant_id', 'organizations.id'], name='fk_memberships_organization_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'user_id'], ['users.tenant_id', 'users.id'], name='fk_memberships_user_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_memberships_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_memberships')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_memberships_scope'),
    sa.UniqueConstraint('tenant_id', 'user_id', 'organization_id', name='uq_memberships_user_organization')
    )
    op.create_index('ix_memberships_organization_id', 'memberships', ['organization_id'], unique=False)
    op.create_index('ix_memberships_user_id', 'memberships', ['user_id'], unique=False)
    op.create_table('workspaces',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('organization_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name=op.f('ck_workspaces_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_workspaces_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'organization_id'], ['organizations.tenant_id', 'organizations.id'], name='fk_workspaces_organization_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_workspaces_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_workspaces')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_workspaces_scope'),
    sa.UniqueConstraint('tenant_id', 'organization_id', 'name', name='uq_workspaces_organization_name')
    )
    op.create_index('ix_workspaces_organization_id', 'workspaces', ['organization_id'], unique=False)
    op.create_table('entities',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('entity_type', sa.Text(), nullable=False),
    sa.Column('canonical_name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
    sa.Column('merged_into_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("(status = 'merged') = (merged_into_id IS NOT NULL)", name=op.f('ck_entities_merged_has_target')),
    sa.CheckConstraint("entity_type IN ('method', 'model', 'dataset', 'metric', 'task', 'benchmark', 'software', 'hardware', 'researcher', 'institution', 'venue')", name=op.f('ck_entities_entity_type_valid')),
    sa.CheckConstraint("status IN ('active', 'merged', 'deprecated')", name=op.f('ck_entities_status_valid')),
    sa.CheckConstraint('length(btrim(canonical_name)) > 0', name=op.f('ck_entities_name_not_blank')),
    sa.CheckConstraint('merged_into_id IS NULL OR merged_into_id <> id', name=op.f('ck_entities_not_merged_into_self')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_entities_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'merged_into_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entities_merged_into_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_entities_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_entities_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_entities')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_entities_scope')
    )
    op.create_index('ix_entities_merged_into_id', 'entities', ['merged_into_id'], unique=False)
    op.create_index('uq_entities_active_name', 'entities', ['tenant_id', 'workspace_id', 'entity_type', sa.literal_column('lower(canonical_name)')], unique=True, postgresql_where=sa.text("status = 'active'"))
    op.create_table('papers',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('title', sa.Text(), nullable=False),
    sa.Column('publication_type', sa.Text(), server_default=sa.text("'other'"), nullable=False),
    sa.Column('venue', sa.Text(), nullable=True),
    sa.Column('year', sa.Integer(), nullable=True),
    sa.Column('retraction_status', sa.Text(), server_default=sa.text("'none'"), nullable=False),
    sa.Column('license', sa.Text(), nullable=True),
    sa.Column('access_basis', sa.Text(), server_default=sa.text("'unknown'"), nullable=False),
    sa.Column('redistribution_allowed', sa.Boolean(), server_default=sa.text('false'), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("access_basis IN ('open', 'uploaded_by_user', 'licensed', 'unknown')", name=op.f('ck_papers_access_basis_valid')),
    sa.CheckConstraint("publication_type IN ('journal_article', 'conference_paper', 'preprint', 'workshop_paper', 'technical_report', 'thesis', 'dataset_paper', 'other')", name=op.f('ck_papers_publication_type_valid')),
    sa.CheckConstraint("retraction_status IN ('none', 'expression_of_concern', 'corrected', 'retracted', 'unknown')", name=op.f('ck_papers_retraction_status_valid')),
    sa.CheckConstraint('length(btrim(title)) > 0', name=op.f('ck_papers_title_not_blank')),
    sa.CheckConstraint('year IS NULL OR year BETWEEN 1900 AND 2200', name=op.f('ck_papers_year_plausible')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_papers_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_papers_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_papers_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_papers')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_papers_scope')
    )
    op.create_table('projection_versions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('projection_name', sa.Text(), nullable=False),
    sa.Column('version', sa.Integer(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'building'"), nullable=False),
    sa.Column('built_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("status IN ('building', 'current', 'stale', 'failed')", name=op.f('ck_projection_versions_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_projection_versions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_projection_versions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_projection_versions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_projection_versions')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_projection_versions_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'projection_name', 'version', name='uq_projection_versions_name_version')
    )
    op.create_table('projects',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('research_focus', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), server_default=sa.text("'active'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("status IN ('active', 'suspended', 'archived')", name=op.f('ck_projects_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_projects_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_projects_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_projects_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_projects')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_projects_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'name', name='uq_projects_workspace_name')
    )
    op.create_table('access_policies',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=True),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('subject_user_id', sa.Uuid(), nullable=False),
    sa.Column('permission', sa.Text(), nullable=False),
    sa.Column('conditions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint('project_id IS NULL OR workspace_id IS NOT NULL', name=op.f('ck_access_policies_project_has_workspace')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_access_policies_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'subject_user_id'], ['users.tenant_id', 'users.id'], name='fk_access_policies_subject_user_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_access_policies_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_access_policies_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_access_policies_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_access_policies')),
    sa.UniqueConstraint('tenant_id', 'id', name='uq_access_policies_scope')
    )
    op.create_index('ix_access_policies_subject_user_id', 'access_policies', ['subject_user_id'], unique=False)
    op.create_index('ix_access_policies_workspace_id', 'access_policies', ['workspace_id'], unique=False)
    op.create_table('condition_sets',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('label', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_condition_sets_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_condition_sets_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_condition_sets_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_condition_sets_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_condition_sets')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_condition_sets_scope')
    )
    op.create_index('ix_condition_sets_project_id', 'condition_sets', ['project_id'], unique=False)
    op.create_table('conflict_assessments',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('side_a_type', sa.Text(), nullable=False),
    sa.Column('side_a_id', sa.Uuid(), nullable=False),
    sa.Column('side_b_type', sa.Text(), nullable=False),
    sa.Column('side_b_id', sa.Uuid(), nullable=False),
    sa.Column('conflict_type', sa.Text(), nullable=True),
    sa.Column('matching_conditions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('differing_conditions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('unknown_conditions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('alternative_explanations', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'candidate'"), nullable=False),
    sa.Column('decision', sa.Text(), nullable=True),
    sa.Column('decision_rationale', sa.Text(), nullable=True),
    sa.Column('decided_by', sa.Uuid(), nullable=True),
    sa.Column('decided_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('supersedes_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("conflict_type IN ('direct_empirical', 'conditional', 'methodological', 'terminological', 'different_scope', 'statistical_uncertainty', 'extraction_artifact', 'insufficient_evidence', 'no_conflict')", name=op.f('ck_conflict_assessments_conflict_type_valid')),
    sa.CheckConstraint("side_a_type IN ('claim', 'result') AND side_b_type IN ('claim', 'result')", name=op.f('ck_conflict_assessments_sides_are_claims_or_results')),
    sa.CheckConstraint("status <> 'assessed' OR (conflict_type IS NOT NULL AND decision IS NOT NULL AND decided_by IS NOT NULL AND decided_at IS NOT NULL)", name=op.f('ck_conflict_assessments_assessed_has_decision')),
    sa.CheckConstraint("status IN ('candidate', 'under_review', 'assessed', 'dismissed')", name=op.f('ck_conflict_assessments_status_valid')),
    sa.CheckConstraint('(side_a_type, side_a_id) <> (side_b_type, side_b_id)', name=op.f('ck_conflict_assessments_sides_are_distinct')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_conflict_assessments_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'decided_by'], ['users.tenant_id', 'users.id'], name='fk_conflict_assessments_decided_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'supersedes_id'], ['conflict_assessments.tenant_id', 'conflict_assessments.workspace_id', 'conflict_assessments.project_id', 'conflict_assessments.id'], name='fk_conflict_assessments_supersedes_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_conflict_assessments_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_conflict_assessments_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_conflict_assessments_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_conflict_assessments')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_conflict_assessments_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_conflict_assessments_project_scope')
    )
    op.create_index('ix_conflict_assessments_decided_by', 'conflict_assessments', ['decided_by'], unique=False)
    op.create_index('ix_conflict_assessments_project_id', 'conflict_assessments', ['project_id'], unique=False)
    op.create_index('ix_conflict_assessments_supersedes_id', 'conflict_assessments', ['supersedes_id'], unique=False)
    op.create_table('coverage_records',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('corpus_snapshot_id', sa.Text(), nullable=False),
    sa.Column('queries', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('retrieval_modes', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('external_sources', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('papers_considered', sa.Integer(), nullable=False),
    sa.Column('limitations', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint('papers_considered >= 0', name=op.f('ck_coverage_records_papers_considered_not_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_coverage_records_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_coverage_records_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_coverage_records_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_coverage_records_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_coverage_records')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_coverage_records_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_coverage_records_project_scope')
    )
    op.create_index('ix_coverage_records_project_id', 'coverage_records', ['project_id'], unique=False)
    op.create_table('dataset_versions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('dataset_entity_id', sa.Uuid(), nullable=False),
    sa.Column('version_label', sa.Text(), nullable=False),
    sa.Column('split_definitions', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('resolution', sa.Text(), nullable=True),
    sa.Column('source', sa.Text(), nullable=True),
    sa.Column('license', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_dataset_versions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'dataset_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_dataset_versions_dataset_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_dataset_versions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_dataset_versions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_dataset_versions')),
    sa.UniqueConstraint('dataset_entity_id', 'version_label', name='uq_dataset_versions_dataset_entity_id_version_label'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_dataset_versions_scope')
    )
    op.create_index('ix_dataset_versions_dataset_entity_id', 'dataset_versions', ['dataset_entity_id'], unique=False)
    op.create_table('entity_identifiers',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('entity_id', sa.Uuid(), nullable=False),
    sa.Column('scheme', sa.Text(), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_entity_identifiers_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entity_identifiers_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_entity_identifiers_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_entity_identifiers_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_entity_identifiers')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_entity_identifiers_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'scheme', 'value', name='uq_entity_identifiers_scheme_value')
    )
    op.create_index('ix_entity_identifiers_entity_id', 'entity_identifiers', ['entity_id'], unique=False)
    op.create_table('entity_merge_events',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('source_entity_id', sa.Uuid(), nullable=False),
    sa.Column('target_entity_id', sa.Uuid(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=False),
    sa.Column('reversible', sa.Boolean(), server_default=sa.text('true'), nullable=False),
    sa.Column('reverts_event_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint('source_entity_id <> target_entity_id', name=op.f('ck_entity_merge_events_distinct_entities')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_entity_merge_events_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'reverts_event_id'], ['entity_merge_events.tenant_id', 'entity_merge_events.workspace_id', 'entity_merge_events.id'], name='fk_entity_merge_events_reverts_event_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'source_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entity_merge_events_source_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'target_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entity_merge_events_target_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_entity_merge_events_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_entity_merge_events_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_entity_merge_events')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_entity_merge_events_scope')
    )
    op.create_index('ix_entity_merge_events_reverts_event_id', 'entity_merge_events', ['reverts_event_id'], unique=False)
    op.create_index('ix_entity_merge_events_source_entity_id', 'entity_merge_events', ['source_entity_id'], unique=False)
    op.create_index('ix_entity_merge_events_target_entity_id', 'entity_merge_events', ['target_entity_id'], unique=False)
    op.create_table('evaluation_protocols',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('metric_entity_id', sa.Uuid(), nullable=False),
    sa.Column('name', sa.Text(), nullable=False),
    sa.Column('implementation', sa.Text(), nullable=True),
    sa.Column('feature_extractor', sa.Text(), nullable=True),
    sa.Column('sample_count', sa.Integer(), nullable=True),
    sa.Column('clip_length', sa.Integer(), nullable=True),
    sa.Column('details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_evaluation_protocols_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'metric_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_evaluation_protocols_metric_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_evaluation_protocols_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_evaluation_protocols_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_evaluation_protocols')),
    sa.UniqueConstraint('metric_entity_id', 'name', name='uq_evaluation_protocols_metric_entity_id_name'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_evaluation_protocols_scope')
    )
    op.create_index('ix_evaluation_protocols_metric_entity_id', 'evaluation_protocols', ['metric_entity_id'], unique=False)
    op.create_table('human_reviews',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('object_type', sa.Text(), nullable=False),
    sa.Column('object_id', sa.Uuid(), nullable=False),
    sa.Column('reviewer_id', sa.Uuid(), nullable=False),
    sa.Column('decision', sa.Text(), nullable=False),
    sa.Column('rationale', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("decision IN ('approved', 'rejected', 'changes_requested')", name=op.f('ck_human_reviews_decision_valid')),
    sa.CheckConstraint("object_type IN ('claim', 'research_question', 'result', 'relationship', 'entity', 'conflict_assessment', 'hypothesis', 'experiment_proposal')", name=op.f('ck_human_reviews_object_type_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_human_reviews_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'reviewer_id'], ['users.tenant_id', 'users.id'], name='fk_human_reviews_reviewer_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_human_reviews_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_human_reviews_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_human_reviews_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_human_reviews')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_human_reviews_scope')
    )
    op.create_index('ix_human_reviews_project_id', 'human_reviews', ['project_id'], unique=False)
    op.create_index('ix_human_reviews_reviewer_id', 'human_reviews', ['reviewer_id'], unique=False)
    op.create_table('kg_nodes',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('projection_version_id', sa.Uuid(), nullable=False),
    sa.Column('node_type', sa.Text(), nullable=False),
    sa.Column('canonical_id', sa.Uuid(), nullable=False),
    sa.Column('label', sa.Text(), nullable=False),
    sa.Column('properties', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("node_type IN ('paper', 'paper_version', 'entity', 'claim', 'experiment', 'result')", name=op.f('ck_kg_nodes_node_type_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_kg_nodes_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'projection_version_id'], ['projection_versions.tenant_id', 'projection_versions.workspace_id', 'projection_versions.id'], name='fk_kg_nodes_projection_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_kg_nodes_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_kg_nodes_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_kg_nodes')),
    sa.UniqueConstraint('projection_version_id', 'node_type', 'canonical_id', name='uq_kg_nodes_canonical'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_kg_nodes_scope')
    )
    op.create_index('ix_kg_nodes_projection_version_id', 'kg_nodes', ['projection_version_id'], unique=False)
    op.create_table('paper_authors',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_id', sa.Uuid(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('name_text', sa.Text(), nullable=False),
    sa.Column('researcher_entity_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_authors_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_paper_authors_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'researcher_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_paper_authors_researcher_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_authors_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_authors_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_authors')),
    sa.UniqueConstraint('paper_id', 'ordinal', name='uq_paper_authors_paper_id_ordinal'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_authors_scope')
    )
    op.create_index('ix_paper_authors_paper_id', 'paper_authors', ['paper_id'], unique=False)
    op.create_index('ix_paper_authors_researcher_entity_id', 'paper_authors', ['researcher_entity_id'], unique=False)
    op.create_table('paper_identifiers',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_id', sa.Uuid(), nullable=False),
    sa.Column('scheme', sa.Text(), nullable=False),
    sa.Column('value', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("scheme IN ('doi', 'arxiv_id', 'openalex_id', 'semantic_scholar_id', 'dblp_key', 'other')", name=op.f('ck_paper_identifiers_scheme_valid')),
    sa.CheckConstraint('length(btrim(value)) > 0', name=op.f('ck_paper_identifiers_value_not_blank')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_identifiers_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_paper_identifiers_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_identifiers_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_identifiers_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_identifiers')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_identifiers_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'scheme', 'value', name='uq_paper_identifiers_scheme_value')
    )
    op.create_index('ix_paper_identifiers_paper_id', 'paper_identifiers', ['paper_id'], unique=False)
    op.create_table('paper_versions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_id', sa.Uuid(), nullable=False),
    sa.Column('version_label', sa.Text(), nullable=False),
    sa.Column('version_kind', sa.Text(), server_default=sa.text("'unknown'"), nullable=False),
    sa.Column('source', sa.Text(), nullable=False),
    sa.Column('released_at', sa.Date(), nullable=True),
    sa.Column('supersedes_version_id', sa.Uuid(), nullable=True),
    sa.Column('primary_asset_id', sa.Uuid(), nullable=True),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_paper_versions_content_hash_is_sha256')),
    sa.CheckConstraint("source IN ('arxiv', 'publisher', 'user_upload', 'institutional_repository', 'other')", name=op.f('ck_paper_versions_source_valid')),
    sa.CheckConstraint("version_kind IN ('preprint', 'accepted_manuscript', 'version_of_record', 'correction', 'retraction_notice', 'unknown')", name=op.f('ck_paper_versions_version_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_versions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_paper_versions_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'supersedes_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_paper_versions_supersedes_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_versions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_versions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_versions')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'content_hash', name='uq_paper_versions_content_hash'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_versions_scope')
    )
    op.create_index('ix_paper_versions_paper_id', 'paper_versions', ['paper_id'], unique=False)
    op.create_index('ix_paper_versions_primary_asset_id', 'paper_versions', ['primary_asset_id'], unique=False)
    op.create_index('ix_paper_versions_supersedes_version_id', 'paper_versions', ['supersedes_version_id'], unique=False)
    op.create_table('project_members',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('user_id', sa.Uuid(), nullable=False),
    sa.Column('role', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("role IN ('org_admin', 'workspace_owner', 'researcher', 'reviewer', 'viewer', 'system_operator')", name=op.f('ck_project_members_role_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_project_members_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'user_id'], ['users.tenant_id', 'users.id'], name='fk_project_members_user_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_project_members_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_project_members_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_project_members_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_members')),
    sa.UniqueConstraint('project_id', 'user_id', name='uq_project_members_project_id_user_id'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_project_members_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_project_members_project_scope')
    )
    op.create_index('ix_project_members_project_id', 'project_members', ['project_id'], unique=False)
    op.create_index('ix_project_members_user_id', 'project_members', ['user_id'], unique=False)
    op.create_table('project_papers',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('paper_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_project_papers_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_project_papers_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_project_papers_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_project_papers_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_project_papers_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_project_papers')),
    sa.UniqueConstraint('project_id', 'paper_id', name='uq_project_papers_project_id_paper_id'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_project_papers_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_project_papers_project_scope')
    )
    op.create_index('ix_project_papers_paper_id', 'project_papers', ['paper_id'], unique=False)
    op.create_index('ix_project_papers_project_id', 'project_papers', ['project_id'], unique=False)
    op.create_table('research_runs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'running'"), nullable=False),
    sa.Column('configuration', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('inputs', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('outputs', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('versions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('error', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'cancelled')", name=op.f('ck_research_runs_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_research_runs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_research_runs_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_research_runs_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_research_runs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_research_runs')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_research_runs_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_research_runs_project_scope')
    )
    op.create_index('ix_research_runs_project_id', 'research_runs', ['project_id'], unique=False)
    op.create_table('retrieval_runs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'running'"), nullable=False),
    sa.Column('configuration', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('inputs', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('outputs', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('versions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('error', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'cancelled')", name=op.f('ck_retrieval_runs_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_retrieval_runs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_retrieval_runs_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_retrieval_runs_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_retrieval_runs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_retrieval_runs')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_retrieval_runs_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_retrieval_runs_project_scope')
    )
    op.create_index('ix_retrieval_runs_project_id', 'retrieval_runs', ['project_id'], unique=False)
    op.create_table('document_assets',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('asset_kind', sa.Text(), nullable=False),
    sa.Column('storage_key', sa.Text(), nullable=False),
    sa.Column('sha256', sa.Text(), nullable=False),
    sa.Column('byte_size', sa.BigInteger(), nullable=False),
    sa.Column('media_type', sa.Text(), nullable=False),
    sa.Column('page_count', sa.Integer(), nullable=True),
    sa.Column('origin_url', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("asset_kind IN ('primary_pdf', 'supplementary_pdf', 'latex_source', 'html_rendering', 'dataset_card', 'code_archive', 'other')", name=op.f('ck_document_assets_asset_kind_valid')),
    sa.CheckConstraint("sha256 ~ '^[0-9a-f]{64}$'", name=op.f('ck_document_assets_sha256_is_sha256')),
    sa.CheckConstraint('byte_size > 0', name=op.f('ck_document_assets_byte_size_positive')),
    sa.CheckConstraint('page_count IS NULL OR page_count > 0', name=op.f('ck_document_assets_page_count_positive')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_document_assets_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_document_assets_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_document_assets_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_document_assets_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_assets')),
    sa.UniqueConstraint('tenant_id', 'storage_key', name='uq_document_assets_storage_key'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_document_assets_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'paper_version_id', 'id', name='uq_document_assets_version_scope')
    )
    op.create_index('ix_document_assets_paper_version_id', 'document_assets', ['paper_version_id'], unique=False)
    op.create_table('hypotheses',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('generating_run_id', sa.Uuid(), nullable=True),
    sa.Column('statement', sa.Text(), nullable=False),
    sa.Column('motivation', sa.Text(), nullable=True),
    sa.Column('null_hypothesis', sa.Text(), nullable=True),
    sa.Column('null_not_applicable_reason', sa.Text(), nullable=True),
    sa.Column('assumptions', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('predicted_observation', sa.Text(), nullable=True),
    sa.Column('coverage_record_id', sa.Uuid(), nullable=True),
    sa.Column('counterevidence_searched_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('feasibility', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'draft'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("origin <> 'system_generated' OR generating_run_id IS NOT NULL", name=op.f('ck_hypotheses_generated_has_run')),
    sa.CheckConstraint("origin IN ('human', 'system_generated')", name=op.f('ck_hypotheses_origin_valid')),
    sa.CheckConstraint("status <> 'accepted' OR (coverage_record_id IS NOT NULL AND counterevidence_searched_at IS NOT NULL)", name=op.f('ck_hypotheses_accepted_has_coverage_and_counterevidence_search')),
    sa.CheckConstraint("status = 'draft' OR null_hypothesis IS NOT NULL OR null_not_applicable_reason IS NOT NULL", name=op.f('ck_hypotheses_null_hypothesis_addressed')),
    sa.CheckConstraint("status IN ('draft', 'proposed', 'under_review', 'accepted', 'rejected', 'archived')", name=op.f('ck_hypotheses_status_valid')),
    sa.CheckConstraint('length(btrim(statement)) > 0', name=op.f('ck_hypotheses_statement_not_blank')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_hypotheses_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'coverage_record_id'], ['coverage_records.tenant_id', 'coverage_records.workspace_id', 'coverage_records.project_id', 'coverage_records.id'], name='fk_hypotheses_coverage_record_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'generating_run_id'], ['research_runs.tenant_id', 'research_runs.workspace_id', 'research_runs.project_id', 'research_runs.id'], name='fk_hypotheses_generating_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_hypotheses_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_hypotheses_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_hypotheses_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_hypotheses')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_hypotheses_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_hypotheses_project_scope')
    )
    op.create_index('ix_hypotheses_coverage_record_id', 'hypotheses', ['coverage_record_id'], unique=False)
    op.create_index('ix_hypotheses_generating_run_id', 'hypotheses', ['generating_run_id'], unique=False)
    op.create_index('ix_hypotheses_project_id', 'hypotheses', ['project_id'], unique=False)
    op.create_table('paper_institutions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_id', sa.Uuid(), nullable=False),
    sa.Column('paper_author_id', sa.Uuid(), nullable=True),
    sa.Column('name_text', sa.Text(), nullable=False),
    sa.Column('institution_entity_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_institutions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'institution_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_paper_institutions_institution_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_author_id'], ['paper_authors.tenant_id', 'paper_authors.workspace_id', 'paper_authors.id'], name='fk_paper_institutions_paper_author_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_paper_institutions_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_institutions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_institutions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_institutions')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_institutions_scope')
    )
    op.create_index('ix_paper_institutions_institution_entity_id', 'paper_institutions', ['institution_entity_id'], unique=False)
    op.create_index('ix_paper_institutions_paper_author_id', 'paper_institutions', ['paper_author_id'], unique=False)
    op.create_index('ix_paper_institutions_paper_id', 'paper_institutions', ['paper_id'], unique=False)
    op.create_table('experiment_proposals',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('hypothesis_id', sa.Uuid(), nullable=False),
    sa.Column('design_summary', sa.Text(), nullable=False),
    sa.Column('condition_set_id', sa.Uuid(), nullable=True),
    sa.Column('datasets', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('metrics', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('controls', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('seeds', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('compute_estimate', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'draft'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("status IN ('draft', 'proposed', 'accepted', 'rejected', 'archived')", name=op.f('ck_experiment_proposals_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_experiment_proposals_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'condition_set_id'], ['condition_sets.tenant_id', 'condition_sets.workspace_id', 'condition_sets.id'], name='fk_experiment_proposals_condition_set_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'hypothesis_id'], ['hypotheses.tenant_id', 'hypotheses.workspace_id', 'hypotheses.project_id', 'hypotheses.id'], name='fk_experiment_proposals_hypothesis_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_experiment_proposals_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_experiment_proposals_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_experiment_proposals_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_experiment_proposals')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_experiment_proposals_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_experiment_proposals_project_scope')
    )
    op.create_index('ix_experiment_proposals_condition_set_id', 'experiment_proposals', ['condition_set_id'], unique=False)
    op.create_index('ix_experiment_proposals_hypothesis_id', 'experiment_proposals', ['hypothesis_id'], unique=False)
    op.create_index('ix_experiment_proposals_project_id', 'experiment_proposals', ['project_id'], unique=False)
    op.create_table('ingestion_jobs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=False),
    sa.Column('state', sa.Text(), server_default=sa.text("'UPLOADED'"), nullable=False),
    sa.Column('failed_stage', sa.Text(), nullable=True),
    sa.Column('failure_class', sa.Text(), nullable=True),
    sa.Column('attempt_count', sa.Integer(), server_default=sa.text('0'), nullable=False),
    sa.Column('error', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("failed_stage IN ('UPLOADED', 'VALIDATING', 'PARSING', 'EXTRACTING', 'VERIFYING', 'PERSISTING', 'INDEXING', 'COMPLETED', 'FAILED', 'NEEDS_REVIEW', 'RETRY_PENDING', 'CANCELLED')", name=op.f('ck_ingestion_jobs_failed_stage_valid')),
    sa.CheckConstraint("failure_class IN ('invalid_input', 'parser_error', 'extraction_schema_violation', 'provider_error', 'budget_exceeded', 'timeout', 'internal_error')", name=op.f('ck_ingestion_jobs_failure_class_valid')),
    sa.CheckConstraint("state IN ('UPLOADED', 'VALIDATING', 'PARSING', 'EXTRACTING', 'VERIFYING', 'PERSISTING', 'INDEXING', 'COMPLETED', 'FAILED', 'NEEDS_REVIEW', 'RETRY_PENDING', 'CANCELLED')", name=op.f('ck_ingestion_jobs_state_valid')),
    sa.CheckConstraint('attempt_count >= 0', name=op.f('ck_ingestion_jobs_attempt_count_not_negative')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_ingestion_jobs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'asset_id'], ['document_assets.tenant_id', 'document_assets.workspace_id', 'document_assets.id'], name='fk_ingestion_jobs_asset_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_ingestion_jobs_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_ingestion_jobs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_ingestion_jobs')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_ingestion_jobs_scope')
    )
    op.create_index('ix_ingestion_jobs_asset_id', 'ingestion_jobs', ['asset_id'], unique=False)
    op.create_table('parse_runs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=False),
    sa.Column('parser_name', sa.Text(), nullable=False),
    sa.Column('parser_version', sa.Text(), nullable=False),
    sa.Column('parser_config_hash', sa.Text(), nullable=True),
    sa.Column('output_storage_key', sa.Text(), nullable=True),
    sa.Column('output_hash', sa.Text(), nullable=True),
    sa.Column('status', sa.Text(), nullable=False),
    sa.Column('page_coordinate_system', sa.Text(), server_default=sa.text("'pdf_points_origin_top_left'"), nullable=False),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("output_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_parse_runs_output_hash_is_sha256')),
    sa.CheckConstraint("parser_config_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_parse_runs_parser_config_hash_is_sha256')),
    sa.CheckConstraint("status IN ('succeeded', 'failed', 'partial')", name=op.f('ck_parse_runs_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_parse_runs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'asset_id'], ['document_assets.tenant_id', 'document_assets.workspace_id', 'document_assets.id'], name='fk_parse_runs_asset_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id', 'asset_id'], ['document_assets.tenant_id', 'document_assets.workspace_id', 'document_assets.paper_version_id', 'document_assets.id'], name='fk_parse_runs_asset_of_version'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_parse_runs_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_parse_runs_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_parse_runs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_parse_runs')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_parse_runs_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'paper_version_id', 'asset_id', 'id', name='uq_parse_runs_locator_scope')
    )
    op.create_index('ix_parse_runs_asset_id', 'parse_runs', ['asset_id'], unique=False)
    op.create_index('ix_parse_runs_paper_version_id', 'parse_runs', ['paper_version_id'], unique=False)
    op.create_table('document_sections',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('parent_section_id', sa.Uuid(), nullable=True),
    sa.Column('ordinal', sa.Integer(), nullable=False),
    sa.Column('heading_text', sa.Text(), nullable=True),
    sa.Column('level', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.Column('section_kind', sa.Text(), server_default=sa.text("'other'"), nullable=False),
    sa.Column('page_start', sa.Integer(), nullable=True),
    sa.Column('page_end', sa.Integer(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("section_kind IN ('abstract', 'introduction', 'related_work', 'method', 'experiments', 'results', 'discussion', 'limitations', 'conclusion', 'appendix', 'references', 'acknowledgements', 'other')", name=op.f('ck_document_sections_section_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_document_sections_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parent_section_id'], ['document_sections.tenant_id', 'document_sections.workspace_id', 'document_sections.id'], name='fk_document_sections_parent_section_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_document_sections_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_document_sections_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_document_sections_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_sections')),
    sa.UniqueConstraint('parse_run_id', 'ordinal', name='uq_document_sections_parse_run_id_ordinal'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_document_sections_scope')
    )
    op.create_index('ix_document_sections_parent_section_id', 'document_sections', ['parent_section_id'], unique=False)
    op.create_index('ix_document_sections_parse_run_id', 'document_sections', ['parse_run_id'], unique=False)
    op.create_table('extraction_runs',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('provider', sa.Text(), nullable=False),
    sa.Column('model_name', sa.Text(), nullable=False),
    sa.Column('model_version', sa.Text(), nullable=True),
    sa.Column('prompt_name', sa.Text(), nullable=False),
    sa.Column('prompt_version', sa.Text(), nullable=False),
    sa.Column('schema_name', sa.Text(), nullable=False),
    sa.Column('schema_version', sa.Text(), nullable=False),
    sa.Column('status', sa.Text(), server_default=sa.text("'running'"), nullable=False),
    sa.Column('token_usage', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('cost_estimate_usd', sa.Numeric(precision=12, scale=6), nullable=True),
    sa.Column('error', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('started_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("(status = 'running') = (finished_at IS NULL)", name=op.f('ck_extraction_runs_finished_at_matches_status')),
    sa.CheckConstraint("status IN ('running', 'succeeded', 'failed', 'cancelled')", name=op.f('ck_extraction_runs_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_extraction_runs_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_extraction_runs_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_extraction_runs_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_extraction_runs_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_extraction_runs')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_extraction_runs_scope')
    )
    op.create_index('ix_extraction_runs_parse_run_id', 'extraction_runs', ['parse_run_id'], unique=False)
    op.create_table('falsification_criteria',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('hypothesis_id', sa.Uuid(), nullable=False),
    sa.Column('observable_outcome', sa.Text(), nullable=False),
    sa.Column('decision_rule', sa.Text(), nullable=False),
    sa.Column('experiment_proposal_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_falsification_criteria_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'experiment_proposal_id'], ['experiment_proposals.tenant_id', 'experiment_proposals.workspace_id', 'experiment_proposals.project_id', 'experiment_proposals.id'], name='fk_falsification_criteria_experiment_proposal_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'hypothesis_id'], ['hypotheses.tenant_id', 'hypotheses.workspace_id', 'hypotheses.project_id', 'hypotheses.id'], name='fk_falsification_criteria_hypothesis_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_falsification_criteria_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_falsification_criteria_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_falsification_criteria_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_falsification_criteria')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_falsification_criteria_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_falsification_criteria_project_scope')
    )
    op.create_index('ix_falsification_criteria_experiment_proposal_id', 'falsification_criteria', ['experiment_proposal_id'], unique=False)
    op.create_index('ix_falsification_criteria_hypothesis_id', 'falsification_criteria', ['hypothesis_id'], unique=False)
    op.create_index('ix_falsification_criteria_project_id', 'falsification_criteria', ['project_id'], unique=False)
    op.create_table('claims',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=True),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('claim_type', sa.Text(), nullable=False),
    sa.Column('proposition', sa.Text(), nullable=False),
    sa.Column('subject_ref', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('predicate', sa.Text(), nullable=True),
    sa.Column('object_ref', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('condition_set_id', sa.Uuid(), nullable=True),
    sa.Column('epistemic_status', sa.Text(), nullable=False),
    sa.Column('qualifiers', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), server_default=sa.text("'proposed'"), nullable=False),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("claim_type IN ('contribution', 'empirical_finding', 'comparative_finding', 'method_property', 'negative_result', 'limitation', 'assumption', 'background', 'future_work')", name=op.f('ck_claims_claim_type_valid')),
    sa.CheckConstraint("epistemic_status <> 'human_asserted' OR (project_id IS NOT NULL AND paper_version_id IS NULL AND origin = 'human_created')", name=op.f('ck_claims_human_asserted_is_project_scoped')),
    sa.CheckConstraint("epistemic_status <> 'system_inferred' OR origin = 'system_inferred'", name=op.f('ck_claims_system_inferred_origin')),
    sa.CheckConstraint("epistemic_status IN ('measured', 'author_reported', 'author_interpreted', 'system_inferred', 'human_asserted')", name=op.f('ck_claims_epistemic_status_valid')),
    sa.CheckConstraint("origin <> 'extracted' OR extraction_run_id IS NOT NULL", name=op.f('ck_claims_extracted_has_run')),
    sa.CheckConstraint("origin IN ('extracted', 'human_created', 'system_inferred')", name=op.f('ck_claims_origin_valid')),
    sa.CheckConstraint("paper_version_id IS NOT NULL OR epistemic_status IN ('human_asserted', 'system_inferred')", name=op.f('ck_claims_paper_claim_has_version')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_claims_review_status_valid')),
    sa.CheckConstraint('length(btrim(proposition)) > 0', name=op.f('ck_claims_proposition_not_blank')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claims_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'condition_set_id'], ['condition_sets.tenant_id', 'condition_sets.workspace_id', 'condition_sets.id'], name='fk_claims_condition_set_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_claims_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_claims_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_claims_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'superseded_by_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claims_superseded_by_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claims_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claims_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claims')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claims_scope')
    )
    op.create_index('ix_claims_condition_set_id', 'claims', ['condition_set_id'], unique=False)
    op.create_index('ix_claims_extraction_run_id', 'claims', ['extraction_run_id'], unique=False)
    op.create_index('ix_claims_paper_version_id', 'claims', ['paper_version_id'], unique=False)
    op.create_index('ix_claims_project_id', 'claims', ['project_id'], unique=False)
    op.create_index('ix_claims_superseded_by_id', 'claims', ['superseded_by_id'], unique=False)
    op.create_table('document_figures',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Uuid(), nullable=True),
    sa.Column('label', sa.Text(), nullable=True),
    sa.Column('caption_text', sa.Text(), nullable=True),
    sa.Column('page', sa.Integer(), nullable=True),
    sa.Column('bounding_box', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_document_figures_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_document_figures_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'section_id'], ['document_sections.tenant_id', 'document_sections.workspace_id', 'document_sections.id'], name='fk_document_figures_section_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_document_figures_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_document_figures_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_figures')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_document_figures_scope')
    )
    op.create_index('ix_document_figures_parse_run_id', 'document_figures', ['parse_run_id'], unique=False)
    op.create_index('ix_document_figures_section_id', 'document_figures', ['section_id'], unique=False)
    op.create_table('document_tables',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('section_id', sa.Uuid(), nullable=True),
    sa.Column('label', sa.Text(), nullable=True),
    sa.Column('caption_text', sa.Text(), nullable=True),
    sa.Column('page', sa.Integer(), nullable=True),
    sa.Column('bounding_box', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('cells', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_document_tables_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_document_tables_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'section_id'], ['document_sections.tenant_id', 'document_sections.workspace_id', 'document_sections.id'], name='fk_document_tables_section_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_document_tables_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_document_tables_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_document_tables')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_document_tables_scope')
    )
    op.create_index('ix_document_tables_parse_run_id', 'document_tables', ['parse_run_id'], unique=False)
    op.create_index('ix_document_tables_section_id', 'document_tables', ['section_id'], unique=False)
    op.create_table('experiments',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('label', sa.Text(), nullable=False),
    sa.Column('description', sa.Text(), nullable=True),
    sa.Column('task_entity_id', sa.Uuid(), nullable=True),
    sa.Column('evaluation_protocol_id', sa.Uuid(), nullable=True),
    sa.Column('condition_set_id', sa.Uuid(), nullable=True),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), server_default=sa.text("'proposed'"), nullable=False),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("origin <> 'extracted' OR extraction_run_id IS NOT NULL", name=op.f('ck_experiments_extracted_has_run')),
    sa.CheckConstraint("origin IN ('extracted', 'human_created', 'system_inferred')", name=op.f('ck_experiments_origin_valid')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_experiments_review_status_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_experiments_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'condition_set_id'], ['condition_sets.tenant_id', 'condition_sets.workspace_id', 'condition_sets.id'], name='fk_experiments_condition_set_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evaluation_protocol_id'], ['evaluation_protocols.tenant_id', 'evaluation_protocols.workspace_id', 'evaluation_protocols.id'], name='fk_experiments_evaluation_protocol_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_experiments_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_experiments_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'superseded_by_id'], ['experiments.tenant_id', 'experiments.workspace_id', 'experiments.id'], name='fk_experiments_superseded_by_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'task_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_experiments_task_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_experiments_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_experiments_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_experiments')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_experiments_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'paper_version_id', 'id', name='uq_experiments_version_scope')
    )
    op.create_index('ix_experiments_condition_set_id', 'experiments', ['condition_set_id'], unique=False)
    op.create_index('ix_experiments_evaluation_protocol_id', 'experiments', ['evaluation_protocol_id'], unique=False)
    op.create_index('ix_experiments_extraction_run_id', 'experiments', ['extraction_run_id'], unique=False)
    op.create_index('ix_experiments_paper_version_id', 'experiments', ['paper_version_id'], unique=False)
    op.create_index('ix_experiments_superseded_by_id', 'experiments', ['superseded_by_id'], unique=False)
    op.create_index('ix_experiments_task_entity_id', 'experiments', ['task_entity_id'], unique=False)
    op.create_table('relationships',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('subject_type', sa.Text(), nullable=False),
    sa.Column('subject_id', sa.Uuid(), nullable=False),
    sa.Column('predicate', sa.Text(), nullable=False),
    sa.Column('object_type', sa.Text(), nullable=False),
    sa.Column('object_id', sa.Uuid(), nullable=False),
    sa.Column('qualifiers', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('basis', sa.Text(), nullable=False),
    sa.Column('inference_rule', sa.Text(), nullable=True),
    sa.Column('inference_inputs', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('reviewer_id', sa.Uuid(), nullable=True),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), server_default=sa.text("'proposed'"), nullable=False),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("basis <> 'human' OR reviewer_id IS NOT NULL", name=op.f('ck_relationships_human_has_reviewer')),
    sa.CheckConstraint("basis <> 'inference' OR (inference_rule IS NOT NULL AND inference_inputs IS NOT NULL)", name=op.f('ck_relationships_inference_has_rule_and_inputs')),
    sa.CheckConstraint("basis IN ('evidence', 'inference', 'human')", name=op.f('ck_relationships_basis_valid')),
    sa.CheckConstraint("object_type IN ('paper', 'paper_version', 'entity', 'claim', 'experiment', 'result')", name=op.f('ck_relationships_object_type_valid')),
    sa.CheckConstraint("origin <> 'extracted' OR extraction_run_id IS NOT NULL", name=op.f('ck_relationships_extracted_has_run')),
    sa.CheckConstraint("origin IN ('extracted', 'human_created', 'system_inferred')", name=op.f('ck_relationships_origin_valid')),
    sa.CheckConstraint("predicate <> 'RELATED_TO' OR basis = 'inference'", name=op.f('ck_relationships_related_to_is_inference')),
    sa.CheckConstraint("predicate IN ('CITES', 'AUTHORED_BY', 'AFFILIATED_WITH', 'PROPOSES', 'EXTENDS', 'VARIANT_OF', 'USES_DATASET', 'EVALUATES_ON_TASK', 'MEASURED_WITH', 'COMPARES_AGAINST', 'REPORTS', 'INTRODUCES_DATASET', 'INTRODUCES_METRIC', 'RELATED_TO')", name=op.f('ck_relationships_predicate_valid')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_relationships_review_status_valid')),
    sa.CheckConstraint("subject_type IN ('paper', 'paper_version', 'entity', 'claim', 'experiment', 'result')", name=op.f('ck_relationships_subject_type_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_relationships_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'reviewer_id'], ['users.tenant_id', 'users.id'], name='fk_relationships_reviewer_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_relationships_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'superseded_by_id'], ['relationships.tenant_id', 'relationships.workspace_id', 'relationships.id'], name='fk_relationships_superseded_by_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_relationships_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_relationships_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_relationships')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_relationships_scope')
    )
    op.create_index('ix_relationships_extraction_run_id', 'relationships', ['extraction_run_id'], unique=False)
    op.create_index('ix_relationships_object', 'relationships', ['object_type', 'object_id'], unique=False)
    op.create_index('ix_relationships_reviewer_id', 'relationships', ['reviewer_id'], unique=False)
    op.create_index('ix_relationships_subject', 'relationships', ['subject_type', 'subject_id'], unique=False)
    op.create_index('ix_relationships_superseded_by_id', 'relationships', ['superseded_by_id'], unique=False)
    op.create_table('research_questions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('question_text', sa.Text(), nullable=False),
    sa.Column('question_kind', sa.Text(), server_default=sa.text("'primary'"), nullable=False),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), server_default=sa.text("'proposed'"), nullable=False),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("origin <> 'extracted' OR extraction_run_id IS NOT NULL", name=op.f('ck_research_questions_extracted_has_run')),
    sa.CheckConstraint("origin IN ('extracted', 'human_created', 'system_inferred')", name=op.f('ck_research_questions_origin_valid')),
    sa.CheckConstraint("question_kind IN ('primary', 'secondary')", name=op.f('ck_research_questions_question_kind_valid')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_research_questions_review_status_valid')),
    sa.CheckConstraint('length(btrim(question_text)) > 0', name=op.f('ck_research_questions_text_not_blank')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_research_questions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_research_questions_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_research_questions_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'superseded_by_id'], ['research_questions.tenant_id', 'research_questions.workspace_id', 'research_questions.id'], name='fk_research_questions_superseded_by_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_research_questions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_research_questions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_research_questions')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_research_questions_scope')
    )
    op.create_index('ix_research_questions_extraction_run_id', 'research_questions', ['extraction_run_id'], unique=False)
    op.create_index('ix_research_questions_paper_version_id', 'research_questions', ['paper_version_id'], unique=False)
    op.create_index('ix_research_questions_superseded_by_id', 'research_questions', ['superseded_by_id'], unique=False)
    op.create_table('claim_entities',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('claim_id', sa.Uuid(), nullable=False),
    sa.Column('entity_id', sa.Uuid(), nullable=False),
    sa.Column('mention_role', sa.Text(), server_default=sa.text("'mention'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claim_entities_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claim_entities_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_claim_entities_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claim_entities_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claim_entities_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_entities')),
    sa.UniqueConstraint('claim_id', 'entity_id', 'mention_role', name='uq_claim_entities_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claim_entities_scope')
    )
    op.create_index('ix_claim_entities_claim_id', 'claim_entities', ['claim_id'], unique=False)
    op.create_index('ix_claim_entities_entity_id', 'claim_entities', ['entity_id'], unique=False)
    op.create_table('claim_relationships',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('claim_id', sa.Uuid(), nullable=False),
    sa.Column('relationship_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claim_relationships_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claim_relationships_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'relationship_id'], ['relationships.tenant_id', 'relationships.workspace_id', 'relationships.id'], name='fk_claim_relationships_relationship_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claim_relationships_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claim_relationships_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_relationships')),
    sa.UniqueConstraint('claim_id', 'relationship_id', name='uq_claim_relationships_claim_id_relationship_id'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claim_relationships_scope')
    )
    op.create_index('ix_claim_relationships_claim_id', 'claim_relationships', ['claim_id'], unique=False)
    op.create_index('ix_claim_relationships_relationship_id', 'claim_relationships', ['relationship_id'], unique=False)
    op.create_table('claim_reviews',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('claim_id', sa.Uuid(), nullable=False),
    sa.Column('reviewer_id', sa.Uuid(), nullable=True),
    sa.Column('from_status', sa.Text(), nullable=False),
    sa.Column('to_status', sa.Text(), nullable=False),
    sa.Column('reason', sa.Text(), nullable=True),
    sa.Column('actor', sa.Text(), server_default=sa.text("'user'"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("(actor = 'user') = (reviewer_id IS NOT NULL)", name=op.f('ck_claim_reviews_user_has_reviewer')),
    sa.CheckConstraint("actor IN ('user', 'system')", name=op.f('ck_claim_reviews_actor_valid')),
    sa.CheckConstraint("from_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_claim_reviews_from_status_valid')),
    sa.CheckConstraint("to_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_claim_reviews_to_status_valid')),
    sa.CheckConstraint('from_status <> to_status', name=op.f('ck_claim_reviews_status_changes')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claim_reviews_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'reviewer_id'], ['users.tenant_id', 'users.id'], name='fk_claim_reviews_reviewer_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claim_reviews_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claim_reviews_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claim_reviews_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_reviews')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claim_reviews_scope')
    )
    op.create_index('ix_claim_reviews_claim_id', 'claim_reviews', ['claim_id'], unique=False)
    op.create_index('ix_claim_reviews_reviewer_id', 'claim_reviews', ['reviewer_id'], unique=False)
    op.create_table('claim_versions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('claim_id', sa.Uuid(), nullable=False),
    sa.Column('version_number', sa.Integer(), nullable=False),
    sa.Column('review_status', sa.Text(), nullable=False),
    sa.Column('change_kind', sa.Text(), nullable=False),
    sa.Column('snapshot', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_claim_versions_review_status_valid')),
    sa.CheckConstraint('version_number >= 1', name=op.f('ck_claim_versions_version_number_positive')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claim_versions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claim_versions_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claim_versions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claim_versions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_versions')),
    sa.UniqueConstraint('claim_id', 'version_number', name='uq_claim_versions_claim_id_version_number'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claim_versions_scope')
    )
    op.create_index('ix_claim_versions_claim_id', 'claim_versions', ['claim_id'], unique=False)
    op.create_table('source_spans',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('asset_id', sa.Uuid(), nullable=False),
    sa.Column('parse_run_id', sa.Uuid(), nullable=False),
    sa.Column('span_kind', sa.Text(), nullable=False),
    sa.Column('section_id', sa.Uuid(), nullable=True),
    sa.Column('page_start', sa.Integer(), nullable=False),
    sa.Column('page_end', sa.Integer(), nullable=False),
    sa.Column('char_start', sa.Integer(), nullable=True),
    sa.Column('char_end', sa.Integer(), nullable=True),
    sa.Column('table_id', sa.Uuid(), nullable=True),
    sa.Column('cell_refs', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('bounding_boxes', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
    sa.Column('exact_text', sa.Text(), nullable=False),
    sa.Column('normalized_text', sa.Text(), nullable=False),
    sa.Column('content_hash', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("content_hash = encode(sha256(convert_to(normalized_text, 'UTF8')), 'hex')", name=op.f('ck_source_spans_content_hash_matches_text')),
    sa.CheckConstraint("content_hash ~ '^[0-9a-f]{64}$'", name=op.f('ck_source_spans_content_hash_is_sha256')),
    sa.CheckConstraint("span_kind IN ('text', 'table_cell', 'table_region', 'figure', 'figure_caption', 'equation', 'reference_entry')", name=op.f('ck_source_spans_span_kind_valid')),
    sa.CheckConstraint("span_kind NOT IN ('table_cell', 'table_region') OR (table_id IS NOT NULL AND cell_refs IS NOT NULL)", name=op.f('ck_source_spans_table_span_has_cells')),
    sa.CheckConstraint("span_kind NOT IN ('text', 'figure_caption') OR char_start IS NOT NULL", name=op.f('ck_source_spans_text_span_has_offsets')),
    sa.CheckConstraint('(char_start IS NULL) = (char_end IS NULL) AND (char_start IS NULL OR (char_start >= 0 AND char_end > char_start))', name=op.f('ck_source_spans_offsets_valid')),
    sa.CheckConstraint('length(exact_text) > 0', name=op.f('ck_source_spans_exact_text_not_empty')),
    sa.CheckConstraint('page_start >= 1 AND page_end >= page_start', name=op.f('ck_source_spans_pages_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_source_spans_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'asset_id'], ['document_assets.tenant_id', 'document_assets.workspace_id', 'document_assets.id'], name='fk_source_spans_asset_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id', 'asset_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.paper_version_id', 'parse_runs.asset_id', 'parse_runs.id'], name='fk_source_spans_locator'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_source_spans_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'parse_run_id'], ['parse_runs.tenant_id', 'parse_runs.workspace_id', 'parse_runs.id'], name='fk_source_spans_parse_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'section_id'], ['document_sections.tenant_id', 'document_sections.workspace_id', 'document_sections.id'], name='fk_source_spans_section_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'table_id'], ['document_tables.tenant_id', 'document_tables.workspace_id', 'document_tables.id'], name='fk_source_spans_table_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_source_spans_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_source_spans_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_source_spans')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_source_spans_scope')
    )
    op.create_index('ix_source_spans_asset_id', 'source_spans', ['asset_id'], unique=False)
    op.create_index('ix_source_spans_paper_version_id', 'source_spans', ['paper_version_id'], unique=False)
    op.create_index('ix_source_spans_parse_run_id', 'source_spans', ['parse_run_id'], unique=False)
    op.create_index('ix_source_spans_section_id', 'source_spans', ['section_id'], unique=False)
    op.create_index('ix_source_spans_table_id', 'source_spans', ['table_id'], unique=False)
    op.create_table('claim_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('claim_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('verification_status', sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('verifier_kind', sa.Text(), nullable=True),
    sa.Column('verifier_id', sa.Text(), nullable=True),
    sa.Column('verifier_version', sa.Text(), nullable=True),
    sa.Column('verifier_score', sa.Numeric(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_claim_evidence_evidence_role_valid')),
    sa.CheckConstraint("verification_status = 'unverified' OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)", name=op.f('ck_claim_evidence_verified_has_verifier')),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_claim_evidence_verification_status_valid')),
    sa.CheckConstraint("verification_status NOT IN ('human_confirmed', 'human_rejected') OR verifier_kind = 'human'", name=op.f('ck_claim_evidence_human_outcome_has_human_verifier')),
    sa.CheckConstraint("verifier_kind IN ('code', 'model', 'human')", name=op.f('ck_claim_evidence_verifier_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_claim_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_claim_evidence_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_claim_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_claim_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_claim_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_claim_evidence')),
    sa.UniqueConstraint('claim_id', 'evidence_span_id', 'evidence_role', name='uq_claim_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_claim_evidence_scope')
    )
    op.create_index('ix_claim_evidence_claim_id', 'claim_evidence', ['claim_id'], unique=False)
    op.create_index('ix_claim_evidence_evidence_span_id', 'claim_evidence', ['evidence_span_id'], unique=False)
    op.create_table('conditions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('condition_set_id', sa.Uuid(), nullable=False),
    sa.Column('key', sa.Text(), nullable=False),
    sa.Column('value_text', sa.Text(), nullable=True),
    sa.Column('value_normalized', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('unit', sa.Text(), nullable=True),
    sa.Column('value_source', sa.Text(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=True),
    sa.Column('inference_basis', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("(value_source = 'not_reported') = (value_text IS NULL)", name=op.f('ck_conditions_not_reported_has_no_value')),
    sa.CheckConstraint("key ~ '^(custom:)?[a-z][a-z0-9_]*$'", name=op.f('ck_conditions_key_format')),
    sa.CheckConstraint("value_source <> 'inferred' OR inference_basis IS NOT NULL", name=op.f('ck_conditions_inferred_has_basis')),
    sa.CheckConstraint("value_source <> 'stated' OR evidence_span_id IS NOT NULL", name=op.f('ck_conditions_stated_has_evidence')),
    sa.CheckConstraint("value_source IN ('stated', 'stated_elsewhere', 'inferred', 'not_reported')", name=op.f('ck_conditions_value_source_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_conditions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'condition_set_id'], ['condition_sets.tenant_id', 'condition_sets.workspace_id', 'condition_sets.id'], name='fk_conditions_condition_set_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_conditions_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_conditions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_conditions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_conditions')),
    sa.UniqueConstraint('condition_set_id', 'key', name='uq_conditions_condition_set_id_key'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_conditions_scope')
    )
    op.create_index('ix_conditions_condition_set_id', 'conditions', ['condition_set_id'], unique=False)
    op.create_index('ix_conditions_evidence_span_id', 'conditions', ['evidence_span_id'], unique=False)
    op.create_table('conflict_assessment_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('conflict_assessment_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('side', sa.Text(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_conflict_assessment_evidence_evidence_role_valid')),
    sa.CheckConstraint("side IN ('a', 'b')", name=op.f('ck_conflict_assessment_evidence_side_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_conflict_assessment_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_conflict_assessment_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'conflict_assessment_id'], ['conflict_assessments.tenant_id', 'conflict_assessments.workspace_id', 'conflict_assessments.project_id', 'conflict_assessments.id'], name='fk_conflict_assessment_evidence_conflict_assessment_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_conflict_assessment_evidence_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_conflict_assessment_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_conflict_assessment_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_conflict_assessment_evidence')),
    sa.UniqueConstraint('conflict_assessment_id', 'evidence_span_id', 'side', name='uq_conflict_assessment_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_conflict_assessment_evidence_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_conflict_assessment_evidence_project_scope')
    )
    op.create_index('ix_conflict_assessment_evidence_conflict_assessment_id', 'conflict_assessment_evidence', ['conflict_assessment_id'], unique=False)
    op.create_index('ix_conflict_assessment_evidence_evidence_span_id', 'conflict_assessment_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_conflict_assessment_evidence_project_id', 'conflict_assessment_evidence', ['project_id'], unique=False)
    op.create_table('entity_aliases',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('entity_id', sa.Uuid(), nullable=False),
    sa.Column('alias_text', sa.Text(), nullable=False),
    sa.Column('alias_kind', sa.Text(), server_default=sa.text("'other'"), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("alias_kind IN ('abbreviation', 'spelling_variant', 'former_name', 'other')", name=op.f('ck_entity_aliases_alias_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_entity_aliases_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entity_aliases_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_entity_aliases_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_entity_aliases_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_entity_aliases_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_entity_aliases')),
    sa.UniqueConstraint('entity_id', 'alias_text', name='uq_entity_aliases_entity_id_alias_text'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_entity_aliases_scope')
    )
    op.create_index('ix_entity_aliases_entity_id', 'entity_aliases', ['entity_id'], unique=False)
    op.create_index('ix_entity_aliases_evidence_span_id', 'entity_aliases', ['evidence_span_id'], unique=False)
    op.create_table('entity_mentions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('entity_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('surface_text', sa.Text(), nullable=False),
    sa.Column('resolution_score', sa.Numeric(), nullable=True),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_entity_mentions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_entity_mentions_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_entity_mentions_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_entity_mentions_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_entity_mentions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_entity_mentions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_entity_mentions')),
    sa.UniqueConstraint('entity_id', 'evidence_span_id', name='uq_entity_mentions_entity_id_evidence_span_id'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_entity_mentions_scope')
    )
    op.create_index('ix_entity_mentions_entity_id', 'entity_mentions', ['entity_id'], unique=False)
    op.create_index('ix_entity_mentions_evidence_span_id', 'entity_mentions', ['evidence_span_id'], unique=False)
    op.create_index('ix_entity_mentions_extraction_run_id', 'entity_mentions', ['extraction_run_id'], unique=False)
    op.create_table('evidence_annotations',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_evidence_annotations_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_evidence_annotations_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_evidence_annotations_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_evidence_annotations_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_evidence_annotations_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_evidence_annotations')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_evidence_annotations_scope')
    )
    op.create_index('ix_evidence_annotations_evidence_span_id', 'evidence_annotations', ['evidence_span_id'], unique=False)
    op.create_index('ix_evidence_annotations_project_id', 'evidence_annotations', ['project_id'], unique=False)
    op.create_table('experiment_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('experiment_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('verification_status', sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('verifier_kind', sa.Text(), nullable=True),
    sa.Column('verifier_id', sa.Text(), nullable=True),
    sa.Column('verifier_version', sa.Text(), nullable=True),
    sa.Column('verifier_score', sa.Numeric(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_experiment_evidence_evidence_role_valid')),
    sa.CheckConstraint("verification_status = 'unverified' OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)", name=op.f('ck_experiment_evidence_verified_has_verifier')),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_experiment_evidence_verification_status_valid')),
    sa.CheckConstraint("verification_status NOT IN ('human_confirmed', 'human_rejected') OR verifier_kind = 'human'", name=op.f('ck_experiment_evidence_human_outcome_has_human_verifier')),
    sa.CheckConstraint("verifier_kind IN ('code', 'model', 'human')", name=op.f('ck_experiment_evidence_verifier_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_experiment_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_experiment_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'experiment_id'], ['experiments.tenant_id', 'experiments.workspace_id', 'experiments.id'], name='fk_experiment_evidence_experiment_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_experiment_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_experiment_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_experiment_evidence')),
    sa.UniqueConstraint('experiment_id', 'evidence_span_id', 'evidence_role', name='uq_experiment_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_experiment_evidence_scope')
    )
    op.create_index('ix_experiment_evidence_evidence_span_id', 'experiment_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_experiment_evidence_experiment_id', 'experiment_evidence', ['experiment_id'], unique=False)
    op.create_table('paper_citations',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('citing_paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('ordinal', sa.Integer(), nullable=True),
    sa.Column('raw_reference_text', sa.Text(), nullable=False),
    sa.Column('parsed_reference', postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    sa.Column('resolved_paper_id', sa.Uuid(), nullable=True),
    sa.Column('reference_entry_span_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_citations_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'citing_paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_paper_citations_citing_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'reference_entry_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_paper_citations_reference_entry_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'resolved_paper_id'], ['papers.tenant_id', 'papers.workspace_id', 'papers.id'], name='fk_paper_citations_resolved_paper_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_citations_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_citations_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_citations')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_citations_scope')
    )
    op.create_index('ix_paper_citations_citing_paper_version_id', 'paper_citations', ['citing_paper_version_id'], unique=False)
    op.create_index('ix_paper_citations_reference_entry_span_id', 'paper_citations', ['reference_entry_span_id'], unique=False)
    op.create_index('ix_paper_citations_resolved_paper_id', 'paper_citations', ['resolved_paper_id'], unique=False)
    op.create_table('relationship_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('relationship_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('verification_status', sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('verifier_kind', sa.Text(), nullable=True),
    sa.Column('verifier_id', sa.Text(), nullable=True),
    sa.Column('verifier_version', sa.Text(), nullable=True),
    sa.Column('verifier_score', sa.Numeric(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_relationship_evidence_evidence_role_valid')),
    sa.CheckConstraint("verification_status = 'unverified' OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)", name=op.f('ck_relationship_evidence_verified_has_verifier')),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_relationship_evidence_verification_status_valid')),
    sa.CheckConstraint("verification_status NOT IN ('human_confirmed', 'human_rejected') OR verifier_kind = 'human'", name=op.f('ck_relationship_evidence_human_outcome_has_human_verifier')),
    sa.CheckConstraint("verifier_kind IN ('code', 'model', 'human')", name=op.f('ck_relationship_evidence_verifier_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_relationship_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_relationship_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'relationship_id'], ['relationships.tenant_id', 'relationships.workspace_id', 'relationships.id'], name='fk_relationship_evidence_relationship_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_relationship_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_relationship_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_relationship_evidence')),
    sa.UniqueConstraint('relationship_id', 'evidence_span_id', 'evidence_role', name='uq_relationship_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_relationship_evidence_scope')
    )
    op.create_index('ix_relationship_evidence_evidence_span_id', 'relationship_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_relationship_evidence_relationship_id', 'relationship_evidence', ['relationship_id'], unique=False)
    op.create_table('research_question_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('research_question_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('verification_status', sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('verifier_kind', sa.Text(), nullable=True),
    sa.Column('verifier_id', sa.Text(), nullable=True),
    sa.Column('verifier_version', sa.Text(), nullable=True),
    sa.Column('verifier_score', sa.Numeric(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_research_question_evidence_evidence_role_valid')),
    sa.CheckConstraint("verification_status = 'unverified' OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)", name=op.f('ck_research_question_evidence_verified_has_verifier')),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_research_question_evidence_verification_status_valid')),
    sa.CheckConstraint("verification_status NOT IN ('human_confirmed', 'human_rejected') OR verifier_kind = 'human'", name=op.f('ck_research_question_evidence_human_outcome_has_human_verifier')),
    sa.CheckConstraint("verifier_kind IN ('code', 'model', 'human')", name=op.f('ck_research_question_evidence_verifier_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_research_question_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_research_question_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'research_question_id'], ['research_questions.tenant_id', 'research_questions.workspace_id', 'research_questions.id'], name='fk_research_question_evidence_research_question_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_research_question_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_research_question_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_research_question_evidence')),
    sa.UniqueConstraint('research_question_id', 'evidence_span_id', 'evidence_role', name='uq_research_question_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_research_question_evidence_scope')
    )
    op.create_index('ix_research_question_evidence_evidence_span_id', 'research_question_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_research_question_evidence_research_question_id', 'research_question_evidence', ['research_question_id'], unique=False)
    op.create_table('kg_edges',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('projection_version_id', sa.Uuid(), nullable=False),
    sa.Column('source_node_id', sa.Uuid(), nullable=False),
    sa.Column('target_node_id', sa.Uuid(), nullable=False),
    sa.Column('predicate', sa.Text(), nullable=False),
    sa.Column('relationship_id', sa.Uuid(), nullable=True),
    sa.Column('citation_id', sa.Uuid(), nullable=True),
    sa.Column('basis', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("basis IN ('evidence', 'inference', 'human')", name=op.f('ck_kg_edges_basis_valid')),
    sa.CheckConstraint("predicate IN ('CITES', 'AUTHORED_BY', 'AFFILIATED_WITH', 'PROPOSES', 'EXTENDS', 'VARIANT_OF', 'USES_DATASET', 'EVALUATES_ON_TASK', 'MEASURED_WITH', 'COMPARES_AGAINST', 'REPORTS', 'INTRODUCES_DATASET', 'INTRODUCES_METRIC', 'RELATED_TO')", name=op.f('ck_kg_edges_predicate_valid')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_kg_edges_review_status_valid')),
    sa.CheckConstraint('num_nonnulls(relationship_id, citation_id) = 1', name=op.f('ck_kg_edges_one_canonical_source')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_kg_edges_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'citation_id'], ['paper_citations.tenant_id', 'paper_citations.workspace_id', 'paper_citations.id'], name='fk_kg_edges_citation_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'projection_version_id'], ['projection_versions.tenant_id', 'projection_versions.workspace_id', 'projection_versions.id'], name='fk_kg_edges_projection_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'relationship_id'], ['relationships.tenant_id', 'relationships.workspace_id', 'relationships.id'], name='fk_kg_edges_relationship_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'source_node_id'], ['kg_nodes.tenant_id', 'kg_nodes.workspace_id', 'kg_nodes.id'], name='fk_kg_edges_source_node_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'target_node_id'], ['kg_nodes.tenant_id', 'kg_nodes.workspace_id', 'kg_nodes.id'], name='fk_kg_edges_target_node_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_kg_edges_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_kg_edges_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_kg_edges')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_kg_edges_scope')
    )
    op.create_index('ix_kg_edges_citation_id', 'kg_edges', ['citation_id'], unique=False)
    op.create_index('ix_kg_edges_projection_version_id', 'kg_edges', ['projection_version_id'], unique=False)
    op.create_index('ix_kg_edges_relationship_id', 'kg_edges', ['relationship_id'], unique=False)
    op.create_index('ix_kg_edges_source_node_id', 'kg_edges', ['source_node_id'], unique=False)
    op.create_index('ix_kg_edges_target_node_id', 'kg_edges', ['target_node_id'], unique=False)
    op.create_table('paper_citation_mentions',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('citation_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_paper_citation_mentions_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'citation_id'], ['paper_citations.tenant_id', 'paper_citations.workspace_id', 'paper_citations.id'], name='fk_paper_citation_mentions_citation_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_paper_citation_mentions_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_paper_citation_mentions_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_paper_citation_mentions_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_paper_citation_mentions')),
    sa.UniqueConstraint('citation_id', 'evidence_span_id', name='uq_paper_citation_mentions_citation_id_evidence_span_id'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_paper_citation_mentions_scope')
    )
    op.create_index('ix_paper_citation_mentions_citation_id', 'paper_citation_mentions', ['citation_id'], unique=False)
    op.create_index('ix_paper_citation_mentions_evidence_span_id', 'paper_citation_mentions', ['evidence_span_id'], unique=False)
    op.create_table('results',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('experiment_id', sa.Uuid(), nullable=False),
    sa.Column('paper_version_id', sa.Uuid(), nullable=False),
    sa.Column('subject_entity_id', sa.Uuid(), nullable=True),
    sa.Column('metric_entity_id', sa.Uuid(), nullable=False),
    sa.Column('protocol_id', sa.Uuid(), nullable=True),
    sa.Column('dataset_version_id', sa.Uuid(), nullable=True),
    sa.Column('value_text', sa.Text(), nullable=False),
    sa.Column('value_numeric', sa.Numeric(), nullable=True),
    sa.Column('unit', sa.Text(), nullable=True),
    sa.Column('direction', sa.Text(), nullable=False),
    sa.Column('value_origin', sa.Text(), nullable=False),
    sa.Column('cited_source_citation_id', sa.Uuid(), nullable=True),
    sa.Column('condition_overrides_id', sa.Uuid(), nullable=True),
    sa.Column('value_matches_evidence', sa.Boolean(), nullable=True),
    sa.Column('extraction_run_id', sa.Uuid(), nullable=True),
    sa.Column('origin', sa.Text(), nullable=False),
    sa.Column('review_status', sa.Text(), server_default=sa.text("'proposed'"), nullable=False),
    sa.Column('superseded_by_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("direction IN ('higher_is_better', 'lower_is_better', 'not_applicable')", name=op.f('ck_results_direction_valid')),
    sa.CheckConstraint("origin <> 'extracted' OR extraction_run_id IS NOT NULL", name=op.f('ck_results_extracted_has_run')),
    sa.CheckConstraint("origin IN ('extracted', 'human_created', 'system_inferred')", name=op.f('ck_results_origin_valid')),
    sa.CheckConstraint("review_status IN ('proposed', 'machine_verified', 'human_verified', 'disputed', 'rejected')", name=op.f('ck_results_review_status_valid')),
    sa.CheckConstraint("value_origin <> 'copied_from_cited_work' OR cited_source_citation_id IS NOT NULL", name=op.f('ck_results_copied_value_has_citation')),
    sa.CheckConstraint("value_origin IN ('own_measurement', 'copied_from_cited_work', 'reproduced_by_authors', 'unclear')", name=op.f('ck_results_value_origin_valid')),
    sa.CheckConstraint('length(btrim(value_text)) > 0', name=op.f('ck_results_value_text_not_blank')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_results_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'cited_source_citation_id'], ['paper_citations.tenant_id', 'paper_citations.workspace_id', 'paper_citations.id'], name='fk_results_cited_source_citation_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'condition_overrides_id'], ['condition_sets.tenant_id', 'condition_sets.workspace_id', 'condition_sets.id'], name='fk_results_condition_overrides_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'dataset_version_id'], ['dataset_versions.tenant_id', 'dataset_versions.workspace_id', 'dataset_versions.id'], name='fk_results_dataset_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'experiment_id'], ['experiments.tenant_id', 'experiments.workspace_id', 'experiments.id'], name='fk_results_experiment_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'extraction_run_id'], ['extraction_runs.tenant_id', 'extraction_runs.workspace_id', 'extraction_runs.id'], name='fk_results_extraction_run_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'metric_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_results_metric_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id', 'experiment_id'], ['experiments.tenant_id', 'experiments.workspace_id', 'experiments.paper_version_id', 'experiments.id'], name='fk_results_experiment_of_version'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'paper_version_id'], ['paper_versions.tenant_id', 'paper_versions.workspace_id', 'paper_versions.id'], name='fk_results_paper_version_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'protocol_id'], ['evaluation_protocols.tenant_id', 'evaluation_protocols.workspace_id', 'evaluation_protocols.id'], name='fk_results_protocol_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'subject_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_results_subject_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'superseded_by_id'], ['results.tenant_id', 'results.workspace_id', 'results.id'], name='fk_results_superseded_by_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_results_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_results_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_results')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_results_scope')
    )
    op.create_index('ix_results_cited_source_citation_id', 'results', ['cited_source_citation_id'], unique=False)
    op.create_index('ix_results_condition_overrides_id', 'results', ['condition_overrides_id'], unique=False)
    op.create_index('ix_results_dataset_version_id', 'results', ['dataset_version_id'], unique=False)
    op.create_index('ix_results_experiment_id', 'results', ['experiment_id'], unique=False)
    op.create_index('ix_results_extraction_run_id', 'results', ['extraction_run_id'], unique=False)
    op.create_index('ix_results_metric_entity_id', 'results', ['metric_entity_id'], unique=False)
    op.create_index('ix_results_paper_version_id', 'results', ['paper_version_id'], unique=False)
    op.create_index('ix_results_protocol_id', 'results', ['protocol_id'], unique=False)
    op.create_index('ix_results_subject_entity_id', 'results', ['subject_entity_id'], unique=False)
    op.create_index('ix_results_superseded_by_id', 'results', ['superseded_by_id'], unique=False)
    op.create_table('experiment_baselines',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('experiment_proposal_id', sa.Uuid(), nullable=False),
    sa.Column('baseline_entity_id', sa.Uuid(), nullable=False),
    sa.Column('reported_result_id', sa.Uuid(), nullable=True),
    sa.Column('comparability', sa.Text(), nullable=True),
    sa.Column('notes', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("comparability IN ('comparable', 'comparable_with_caveats', 'not_comparable')", name=op.f('ck_experiment_baselines_comparability_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_experiment_baselines_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'baseline_entity_id'], ['entities.tenant_id', 'entities.workspace_id', 'entities.id'], name='fk_experiment_baselines_baseline_entity_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'experiment_proposal_id'], ['experiment_proposals.tenant_id', 'experiment_proposals.workspace_id', 'experiment_proposals.project_id', 'experiment_proposals.id'], name='fk_experiment_baselines_experiment_proposal_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_experiment_baselines_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'reported_result_id'], ['results.tenant_id', 'results.workspace_id', 'results.id'], name='fk_experiment_baselines_reported_result_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_experiment_baselines_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_experiment_baselines_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_experiment_baselines')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_experiment_baselines_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_experiment_baselines_project_scope')
    )
    op.create_index('ix_experiment_baselines_baseline_entity_id', 'experiment_baselines', ['baseline_entity_id'], unique=False)
    op.create_index('ix_experiment_baselines_experiment_proposal_id', 'experiment_baselines', ['experiment_proposal_id'], unique=False)
    op.create_index('ix_experiment_baselines_project_id', 'experiment_baselines', ['project_id'], unique=False)
    op.create_index('ix_experiment_baselines_reported_result_id', 'experiment_baselines', ['reported_result_id'], unique=False)
    op.create_table('hypothesis_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('project_id', sa.Uuid(), nullable=False),
    sa.Column('hypothesis_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=True),
    sa.Column('claim_id', sa.Uuid(), nullable=True),
    sa.Column('result_id', sa.Uuid(), nullable=True),
    sa.Column('note', sa.Text(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_hypothesis_evidence_evidence_role_valid')),
    sa.CheckConstraint('num_nonnulls(evidence_span_id, claim_id, result_id) = 1', name=op.f('ck_hypothesis_evidence_exactly_one_target')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_hypothesis_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'claim_id'], ['claims.tenant_id', 'claims.workspace_id', 'claims.id'], name='fk_hypothesis_evidence_claim_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_hypothesis_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id', 'hypothesis_id'], ['hypotheses.tenant_id', 'hypotheses.workspace_id', 'hypotheses.project_id', 'hypotheses.id'], name='fk_hypothesis_evidence_hypothesis_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'project_id'], ['projects.tenant_id', 'projects.workspace_id', 'projects.id'], name='fk_hypothesis_evidence_project_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'result_id'], ['results.tenant_id', 'results.workspace_id', 'results.id'], name='fk_hypothesis_evidence_result_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_hypothesis_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_hypothesis_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_hypothesis_evidence')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_hypothesis_evidence_scope'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'project_id', 'id', name='uq_hypothesis_evidence_project_scope')
    )
    op.create_index('ix_hypothesis_evidence_claim_id', 'hypothesis_evidence', ['claim_id'], unique=False)
    op.create_index('ix_hypothesis_evidence_evidence_span_id', 'hypothesis_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_hypothesis_evidence_hypothesis_id', 'hypothesis_evidence', ['hypothesis_id'], unique=False)
    op.create_index('ix_hypothesis_evidence_project_id', 'hypothesis_evidence', ['project_id'], unique=False)
    op.create_index('ix_hypothesis_evidence_result_id', 'hypothesis_evidence', ['result_id'], unique=False)
    op.create_table('result_evidence',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('result_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=False),
    sa.Column('evidence_role', sa.Text(), nullable=False),
    sa.Column('verification_status', sa.Text(), server_default=sa.text("'unverified'"), nullable=False),
    sa.Column('verification_details', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False),
    sa.Column('verifier_kind', sa.Text(), nullable=True),
    sa.Column('verifier_id', sa.Text(), nullable=True),
    sa.Column('verifier_version', sa.Text(), nullable=True),
    sa.Column('verifier_score', sa.Numeric(), nullable=True),
    sa.Column('checked_at', sa.DateTime(timezone=True), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False),
    sa.CheckConstraint("evidence_role IN ('support', 'refute', 'context')", name=op.f('ck_result_evidence_evidence_role_valid')),
    sa.CheckConstraint("verification_status = 'unverified' OR (verifier_kind IS NOT NULL AND checked_at IS NOT NULL)", name=op.f('ck_result_evidence_verified_has_verifier')),
    sa.CheckConstraint("verification_status IN ('unverified', 'locator_verified', 'support_verified', 'failed', 'human_confirmed', 'human_rejected')", name=op.f('ck_result_evidence_verification_status_valid')),
    sa.CheckConstraint("verification_status NOT IN ('human_confirmed', 'human_rejected') OR verifier_kind = 'human'", name=op.f('ck_result_evidence_human_outcome_has_human_verifier')),
    sa.CheckConstraint("verifier_kind IN ('code', 'model', 'human')", name=op.f('ck_result_evidence_verifier_kind_valid')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_result_evidence_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_result_evidence_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'result_id'], ['results.tenant_id', 'results.workspace_id', 'results.id'], name='fk_result_evidence_result_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_result_evidence_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_result_evidence_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_result_evidence')),
    sa.UniqueConstraint('result_id', 'evidence_span_id', 'evidence_role', name='uq_result_evidence_link'),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_result_evidence_scope')
    )
    op.create_index('ix_result_evidence_evidence_span_id', 'result_evidence', ['evidence_span_id'], unique=False)
    op.create_index('ix_result_evidence_result_id', 'result_evidence', ['result_id'], unique=False)
    op.create_table('result_uncertainties',
    sa.Column('id', sa.Uuid(), server_default=sa.text('uuidv7()'), nullable=False),
    sa.Column('tenant_id', sa.Uuid(), nullable=False),
    sa.Column('workspace_id', sa.Uuid(), nullable=False),
    sa.Column('result_id', sa.Uuid(), nullable=False),
    sa.Column('kind', sa.Text(), nullable=False),
    sa.Column('value_text', sa.Text(), nullable=True),
    sa.Column('value', sa.Numeric(), nullable=True),
    sa.Column('lower_bound', sa.Numeric(), nullable=True),
    sa.Column('upper_bound', sa.Numeric(), nullable=True),
    sa.Column('sample_count', sa.Integer(), nullable=True),
    sa.Column('evidence_span_id', sa.Uuid(), nullable=True),
    sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
    sa.Column('created_by', sa.Uuid(), nullable=True),
    sa.CheckConstraint("kind IN ('std_dev', 'std_error', 'confidence_interval', 'min_max', 'not_reported')", name=op.f('ck_result_uncertainties_kind_valid')),
    sa.CheckConstraint('sample_count IS NULL OR sample_count > 0', name=op.f('ck_result_uncertainties_sample_count_positive')),
    sa.ForeignKeyConstraint(['tenant_id', 'created_by'], ['users.tenant_id', 'users.id'], name='fk_result_uncertainties_created_by'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'evidence_span_id'], ['source_spans.tenant_id', 'source_spans.workspace_id', 'source_spans.id'], name='fk_result_uncertainties_evidence_span_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id', 'result_id'], ['results.tenant_id', 'results.workspace_id', 'results.id'], name='fk_result_uncertainties_result_id'),
    sa.ForeignKeyConstraint(['tenant_id', 'workspace_id'], ['workspaces.tenant_id', 'workspaces.id'], name='fk_result_uncertainties_workspace_id'),
    sa.ForeignKeyConstraint(['tenant_id'], ['tenants.id'], name='fk_result_uncertainties_tenant_id'),
    sa.PrimaryKeyConstraint('id', name=op.f('pk_result_uncertainties')),
    sa.UniqueConstraint('tenant_id', 'workspace_id', 'id', name='uq_result_uncertainties_scope')
    )
    op.create_index('ix_result_uncertainties_evidence_span_id', 'result_uncertainties', ['evidence_span_id'], unique=False)
    op.create_index('ix_result_uncertainties_result_id', 'result_uncertainties', ['result_id'], unique=False)
    # paper_versions and document_assets reference each other, so this key is added last.
    op.create_foreign_key(
        'fk_paper_versions_primary_asset_id',
        'paper_versions',
        'document_assets',
        ['tenant_id', 'workspace_id', 'primary_asset_id'],
        ['tenant_id', 'workspace_id', 'id'],
    )
    _install_rules()


# --------------------------------------------------------------------------------------------
# Rules that table definitions cannot express: tenant isolation, immutability and the
# cross-row invariants of docs/research/scientific-ontology.md §6.
#
# The lists below are frozen on purpose. A migration must keep doing the same thing after the
# application's table definitions have moved on.
# --------------------------------------------------------------------------------------------

TENANT_TABLES = (
    "users",
    "audit_events",
    "evaluation_runs",
    "organizations",
    "outbox_events",
    "memberships",
    "workspaces",
    "entities",
    "papers",
    "projection_versions",
    "projects",
    "access_policies",
    "condition_sets",
    "conflict_assessments",
    "coverage_records",
    "dataset_versions",
    "entity_identifiers",
    "entity_merge_events",
    "evaluation_protocols",
    "human_reviews",
    "kg_nodes",
    "paper_authors",
    "paper_identifiers",
    "paper_versions",
    "project_members",
    "project_papers",
    "research_runs",
    "retrieval_runs",
    "document_assets",
    "hypotheses",
    "paper_institutions",
    "experiment_proposals",
    "ingestion_jobs",
    "parse_runs",
    "document_sections",
    "extraction_runs",
    "falsification_criteria",
    "claims",
    "document_figures",
    "document_tables",
    "experiments",
    "relationships",
    "research_questions",
    "claim_entities",
    "claim_relationships",
    "claim_reviews",
    "claim_versions",
    "source_spans",
    "claim_evidence",
    "conditions",
    "conflict_assessment_evidence",
    "entity_aliases",
    "entity_mentions",
    "evidence_annotations",
    "experiment_evidence",
    "paper_citations",
    "relationship_evidence",
    "research_question_evidence",
    "kg_edges",
    "paper_citation_mentions",
    "results",
    "experiment_baselines",
    "hypothesis_evidence",
    "result_evidence",
    "result_uncertainties",
)

# Tables whose rows may change after insert; a trigger maintains updated_at and row_version.
VERSIONED_TABLES = (
    "users",
    "workspaces",
    "entities",
    "papers",
    "projection_versions",
    "projects",
    "conflict_assessments",
    "dataset_versions",
    "evaluation_protocols",
    "hypotheses",
    "experiment_proposals",
    "ingestion_jobs",
    "claims",
    "experiments",
    "relationships",
    "research_questions",
    "claim_evidence",
    "experiment_evidence",
    "relationship_evidence",
    "research_question_evidence",
    "results",
    "result_evidence",
)

# Invariant I2: rows are written once and never changed or deleted.
IMMUTABLE_TABLES = (
    "document_assets",
    "parse_runs",
    "document_sections",
    "document_tables",
    "document_figures",
    "source_spans",
    "claim_versions",
    "claim_reviews",
    "human_reviews",
    "entity_merge_events",
    "audit_events",
)

# Columns that never change after insert. Corrections create a new row that supersedes the old
# one (decision OQ-4), so the content of a reviewed item cannot be edited underneath a review.
IMMUTABLE_COLUMNS = {
    "paper_versions": ("paper_id", "content_hash"),  # invariant I3
    "users": ("issuer", "external_subject"),
    "entities": ("entity_type",),
    "claims": (
        "paper_version_id",
        "project_id",
        "claim_type",
        "proposition",
        "subject_ref",
        "predicate",
        "object_ref",
        "condition_set_id",
        "epistemic_status",
        "qualifiers",
        "extraction_run_id",
        "origin",
    ),
    "research_questions": (
        "paper_version_id",
        "question_text",
        "question_kind",
        "extraction_run_id",
        "origin",
    ),
    "experiments": ("paper_version_id", "extraction_run_id", "origin"),
    "results": (
        "experiment_id",
        "paper_version_id",
        "subject_entity_id",
        "metric_entity_id",
        "protocol_id",
        "dataset_version_id",
        "value_text",
        "value_numeric",
        "unit",
        "direction",
        "value_origin",
        "cited_source_citation_id",
        "condition_overrides_id",
        "extraction_run_id",
        "origin",
    ),
    "relationships": (
        "subject_type",
        "subject_id",
        "predicate",
        "object_type",
        "object_id",
        "basis",
        "extraction_run_id",
        "origin",
    ),
    "claim_evidence": ("claim_id", "evidence_span_id", "evidence_role"),
    "research_question_evidence": ("research_question_id", "evidence_span_id", "evidence_role"),
    "experiment_evidence": ("experiment_id", "evidence_span_id", "evidence_role"),
    "result_evidence": ("result_id", "evidence_span_id", "evidence_role"),
    "relationship_evidence": ("relationship_id", "evidence_span_id", "evidence_role"),
}

# Items that follow the review lifecycle of ontology §5.2.
REVIEWED_TABLES = ("claims", "research_questions", "experiments", "results", "relationships")

# Invariant I1: (item table, evidence link table, link column).
ACCEPTANCE_RULES = (
    ("claims", "claim_evidence", "claim_id"),
    ("research_questions", "research_question_evidence", "research_question_id"),
    ("results", "result_evidence", "result_id"),
)

# (table, column, required entity type)
ENTITY_TYPE_RULES = (
    ("dataset_versions", "dataset_entity_id", "dataset"),
    ("evaluation_protocols", "metric_entity_id", "metric"),
    ("results", "metric_entity_id", "metric"),
    ("experiments", "task_entity_id", "task"),
)

# (table, (type column, id column), ...)
TYPED_REFERENCE_RULES = (
    ("relationships", ("subject_type", "subject_id"), ("object_type", "object_id")),
    ("conflict_assessments", ("side_a_type", "side_a_id"), ("side_b_type", "side_b_id")),
    ("human_reviews", ("object_type", "object_id")),
)

FUNCTIONS = r"""
-- The tenant of the current transaction. The application sets app.tenant_id from the
-- authenticated session at the start of every unit of work; it is never taken from a client.
CREATE FUNCTION app_current_tenant() RETURNS uuid
LANGUAGE sql STABLE
AS $$ SELECT NULLIF(current_setting('app.tenant_id', true), '')::uuid $$;

-- Looks up who a verified identity is before any tenant is known. This is the only way to read
-- across tenants, and it returns nothing but the identifiers needed to open a session.
CREATE FUNCTION resolve_principal(p_issuer text, p_subject text)
RETURNS TABLE (user_id uuid, tenant_id uuid, user_status text, tenant_status text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT u.id, u.tenant_id, u.status, t.status
  FROM users u JOIN tenants t ON t.id = u.tenant_id
  WHERE u.issuer = p_issuer AND u.external_subject = p_subject
$$;

CREATE FUNCTION forbid_change() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'invariant I2: % on % is not allowed, the record is immutable',
    TG_OP, TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$$;

CREATE FUNCTION forbid_column_change() RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
  before jsonb := to_jsonb(OLD);
  after jsonb := to_jsonb(NEW);
  i integer;
BEGIN
  FOR i IN 0 .. TG_NARGS - 1 LOOP
    IF before -> TG_ARGV[i] IS DISTINCT FROM after -> TG_ARGV[i] THEN
      RAISE EXCEPTION 'invariant I2: %.% cannot change after insert; create a new version',
        TG_TABLE_NAME, TG_ARGV[i] USING ERRCODE = 'check_violation';
    END IF;
  END LOOP;
  RETURN NEW;
END
$$;

CREATE FUNCTION touch_row() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  NEW.updated_at := now();
  NEW.row_version := OLD.row_version + 1;
  RETURN NEW;
END
$$;

-- Review lifecycle of ontology §5.2. Items always start as proposed.
CREATE FUNCTION enforce_review_transition() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.review_status <> 'proposed' THEN
      RAISE EXCEPTION 'review lifecycle: % must be inserted as proposed, not %',
        TG_TABLE_NAME, NEW.review_status USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.review_status IS DISTINCT FROM OLD.review_status
    AND (OLD.review_status, NEW.review_status) NOT IN (
      ('proposed', 'machine_verified'),
      ('proposed', 'human_verified'),
      ('proposed', 'rejected'),
      ('machine_verified', 'human_verified'),
      ('machine_verified', 'disputed'),
      ('human_verified', 'disputed'),
      ('disputed', 'human_verified'),
      ('disputed', 'rejected'),
      ('rejected', 'proposed'))
  THEN
    RAISE EXCEPTION 'review lifecycle: % cannot move from % to %',
      TG_TABLE_NAME, OLD.review_status, NEW.review_status USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

-- The checks below run with the owner's rights so that row-level security can never hide the
-- rows they need to see. They only ever answer yes or no.

-- Invariant I1. Arguments: item table, link table, link column, id column of the changed row.
CREATE FUNCTION assert_accepted_has_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  item_id uuid;
  violated boolean;
BEGIN
  IF TG_OP = 'INSERT' THEN
    item_id := (to_jsonb(NEW) ->> TG_ARGV[3])::uuid;
  ELSE
    item_id := (to_jsonb(OLD) ->> TG_ARGV[3])::uuid;
  END IF;
  EXECUTE format(
    'SELECT EXISTS (
       SELECT 1 FROM %1$I item
       WHERE item.id = $1
         AND item.review_status IN (''machine_verified'', ''human_verified'')
         AND item.paper_version_id IS NOT NULL
         AND NOT EXISTS (
           SELECT 1
           FROM %2$I link
           JOIN source_spans span ON span.id = link.evidence_span_id
           WHERE link.%3$I = item.id
             AND link.evidence_role = ''support''
             AND link.verification_status IN (''support_verified'', ''human_confirmed'')
             AND span.paper_version_id = item.paper_version_id))',
    TG_ARGV[0], TG_ARGV[1], TG_ARGV[2])
  INTO violated USING item_id;
  IF violated THEN
    RAISE EXCEPTION
      'invariant I1: accepted % % has no verified supporting evidence from its own paper version',
      TG_ARGV[0], item_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END
$$;

-- Invariant I4. Argument: id column of the changed row.
CREATE FUNCTION assert_relationship_has_evidence() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  item_id uuid;
BEGIN
  IF TG_OP = 'INSERT' THEN
    item_id := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
  ELSE
    item_id := (to_jsonb(OLD) ->> TG_ARGV[0])::uuid;
  END IF;
  IF EXISTS (
    SELECT 1 FROM relationships r
    WHERE r.id = item_id AND r.basis = 'evidence'
      AND NOT EXISTS (SELECT 1 FROM relationship_evidence e WHERE e.relationship_id = r.id))
  THEN
    RAISE EXCEPTION 'invariant I4: relationship % has basis evidence but no evidence link',
      item_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END
$$;

-- Invariant I8. Argument: id column of the changed row.
CREATE FUNCTION assert_hypothesis_has_criterion() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  item_id uuid;
BEGIN
  IF TG_OP = 'INSERT' THEN
    item_id := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
  ELSE
    item_id := (to_jsonb(OLD) ->> TG_ARGV[0])::uuid;
  END IF;
  IF EXISTS (
    SELECT 1 FROM hypotheses h
    WHERE h.id = item_id AND h.status = 'accepted'
      AND NOT EXISTS (SELECT 1 FROM falsification_criteria f WHERE f.hypothesis_id = h.id))
  THEN
    RAISE EXCEPTION 'invariant I8: accepted hypothesis % has no falsification criterion',
      item_id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END
$$;

-- A paper version is defined by the bytes of its primary asset (ontology §3.2).
CREATE FUNCTION assert_version_has_primary_asset() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  IF NOT EXISTS (
    SELECT 1
    FROM paper_versions v
    JOIN document_assets a ON a.id = v.primary_asset_id AND a.paper_version_id = v.id
    WHERE v.id = NEW.id AND a.sha256 = v.content_hash)
  THEN
    RAISE EXCEPTION
      'invariant I3: paper version % needs a primary asset whose sha256 equals its content_hash',
      NEW.id USING ERRCODE = 'check_violation';
  END IF;
  RETURN NULL;
END
$$;

-- Invariant I5 for references that carry their target type in a column.
CREATE FUNCTION typed_ref_exists(p_tenant uuid, p_workspace uuid, p_type text, p_id uuid)
RETURNS boolean
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  target text;
  found boolean;
BEGIN
  target := CASE p_type
    WHEN 'paper' THEN 'papers'
    WHEN 'paper_version' THEN 'paper_versions'
    WHEN 'entity' THEN 'entities'
    WHEN 'claim' THEN 'claims'
    WHEN 'research_question' THEN 'research_questions'
    WHEN 'experiment' THEN 'experiments'
    WHEN 'result' THEN 'results'
    WHEN 'relationship' THEN 'relationships'
    WHEN 'conflict_assessment' THEN 'conflict_assessments'
    WHEN 'hypothesis' THEN 'hypotheses'
    WHEN 'experiment_proposal' THEN 'experiment_proposals'
  END;
  IF target IS NULL OR p_id IS NULL THEN
    RETURN false;
  END IF;
  EXECUTE format(
    'SELECT EXISTS (SELECT 1 FROM %I WHERE tenant_id = $1 AND workspace_id = $2 AND id = $3)',
    target)
  INTO found USING p_tenant, p_workspace, p_id;
  RETURN found;
END
$$;

-- Arguments: pairs of (type column, id column).
CREATE FUNCTION assert_typed_refs() RETURNS trigger
LANGUAGE plpgsql
AS $$
DECLARE
  payload jsonb := to_jsonb(NEW);
  i integer := 0;
BEGIN
  WHILE i < TG_NARGS LOOP
    IF NOT typed_ref_exists(
      NEW.tenant_id, NEW.workspace_id, payload ->> TG_ARGV[i], (payload ->> TG_ARGV[i + 1])::uuid)
    THEN
      RAISE EXCEPTION 'invariant I5: %.% does not reference a % in the same workspace',
        TG_TABLE_NAME, TG_ARGV[i + 1], payload ->> TG_ARGV[i]
        USING ERRCODE = 'foreign_key_violation';
    END IF;
    i := i + 2;
  END LOOP;
  RETURN NEW;
END
$$;

-- Arguments: entity column, required entity type.
CREATE FUNCTION assert_entity_type() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  entity_id uuid := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
BEGIN
  IF entity_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM entities e WHERE e.id = entity_id AND e.entity_type = TG_ARGV[1])
  THEN
    RAISE EXCEPTION '%.% must reference an entity of type %',
      TG_TABLE_NAME, TG_ARGV[0], TG_ARGV[1] USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;
"""

FUNCTION_SIGNATURES = (
    "assert_entity_type()",
    "assert_typed_refs()",
    "typed_ref_exists(uuid, uuid, text, uuid)",
    "assert_version_has_primary_asset()",
    "assert_hypothesis_has_criterion()",
    "assert_relationship_has_evidence()",
    "assert_accepted_has_evidence()",
    "enforce_review_transition()",
    "touch_row()",
    "forbid_column_change()",
    "forbid_change()",
    "resolve_principal(text, text)",
    "app_current_tenant()",
)


def _run(sql: str) -> None:
    """Execute SQL exactly as written (PL/pgSQL bodies contain % and several statements)."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _deferred(name: str, table: str, events: str, function_call: str) -> str:
    # Checked at commit, so one transaction may insert an item together with what it requires.
    return (
        f"CREATE CONSTRAINT TRIGGER {name} AFTER {events} ON {table} "
        f"DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION {function_call};"
    )


def _install_rules() -> None:
    statements: list[str] = [FUNCTIONS]

    # Invariant I5: every tenant-owned table is isolated by row-level security. The schema owner
    # (migrations, provisioning) is exempt; the application role is not and cannot bypass it.
    statements.append(
        "ALTER TABLE tenants ENABLE ROW LEVEL SECURITY;"
        "CREATE POLICY tenant_isolation ON tenants "
        "USING (id = app_current_tenant()) WITH CHECK (id = app_current_tenant());"
    )
    for table in TENANT_TABLES:
        statements.append(
            f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY;"
            f"CREATE POLICY tenant_isolation ON {table} "
            "USING (tenant_id = app_current_tenant()) "
            "WITH CHECK (tenant_id = app_current_tenant());"
        )

    for table in VERSIONED_TABLES:
        statements.append(
            f"CREATE TRIGGER {table}_touch BEFORE UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION touch_row();"
        )
    for table in IMMUTABLE_TABLES:
        statements.append(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION forbid_change();"
        )
    for table, columns in IMMUTABLE_COLUMNS.items():
        arguments = ", ".join(f"'{column}'" for column in columns)
        statements.append(
            f"CREATE TRIGGER {table}_immutable_columns BEFORE UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION forbid_column_change({arguments});"
        )
    for table in REVIEWED_TABLES:
        statements.append(
            f"CREATE TRIGGER {table}_review_transition BEFORE INSERT OR UPDATE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION enforce_review_transition();"
        )

    statements.append(
        # The primary asset is attached once, in the transaction that creates the version.
        "CREATE TRIGGER paper_versions_primary_asset_set_once "
        "BEFORE UPDATE ON paper_versions FOR EACH ROW "
        "WHEN (OLD.primary_asset_id IS NOT NULL "
        "AND NEW.primary_asset_id IS DISTINCT FROM OLD.primary_asset_id) "
        "EXECUTE FUNCTION forbid_change();"
        # Finished extraction runs are immutable (invariant I2).
        "CREATE TRIGGER extraction_runs_finished_immutable "
        "BEFORE UPDATE ON extraction_runs FOR EACH ROW "
        "WHEN (OLD.status <> 'running') EXECUTE FUNCTION forbid_change();"
        "CREATE TRIGGER extraction_runs_no_delete "
        "BEFORE DELETE ON extraction_runs FOR EACH ROW EXECUTE FUNCTION forbid_change();"
    )

    statements.append(
        _deferred(
            "paper_versions_has_primary_asset",
            "paper_versions",
            "INSERT OR UPDATE",
            "assert_version_has_primary_asset()",
        )
    )
    for item_table, link_table, link_column in ACCEPTANCE_RULES:
        arguments = f"'{item_table}', '{link_table}', '{link_column}'"
        statements.append(
            _deferred(
                f"{item_table}_accepted_has_evidence",
                item_table,
                "INSERT OR UPDATE",
                f"assert_accepted_has_evidence({arguments}, 'id')",
            )
        )
        statements.append(
            _deferred(
                f"{link_table}_keeps_acceptance",
                link_table,
                "UPDATE OR DELETE",
                f"assert_accepted_has_evidence({arguments}, '{link_column}')",
            )
        )
    statements.append(
        _deferred(
            "relationships_has_evidence",
            "relationships",
            "INSERT OR UPDATE",
            "assert_relationship_has_evidence('id')",
        )
        + _deferred(
            "relationship_evidence_keeps_basis",
            "relationship_evidence",
            "DELETE",
            "assert_relationship_has_evidence('relationship_id')",
        )
        + _deferred(
            "hypotheses_has_criterion",
            "hypotheses",
            "INSERT OR UPDATE",
            "assert_hypothesis_has_criterion('id')",
        )
        + _deferred(
            "falsification_criteria_keeps_acceptance",
            "falsification_criteria",
            "UPDATE OR DELETE",
            "assert_hypothesis_has_criterion('hypothesis_id')",
        )
    )

    for table, column, entity_type in ENTITY_TYPE_RULES:
        statements.append(
            f"CREATE TRIGGER {table}_{column}_type BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION assert_entity_type('{column}', '{entity_type}');"
        )
    for table, *pairs in TYPED_REFERENCE_RULES:
        arguments = ", ".join(f"'{type_column}', '{id_column}'" for type_column, id_column in pairs)
        statements.append(
            f"CREATE TRIGGER {table}_typed_refs BEFORE INSERT OR UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION assert_typed_refs({arguments});"
        )

    for statement in statements:
        _run(statement)


def downgrade() -> None:
    for table in reversed(ALL_TABLES):
        _run(f"DROP TABLE IF EXISTS {table} CASCADE;")
    for signature in FUNCTION_SIGNATURES:
        _run(f"DROP FUNCTION IF EXISTS {signature};")


# Creation order of every table in this revision.
ALL_TABLES = (
    "model_registry",
    "prompt_registry",
    "schema_registry",
    "tenants",
    "users",
    "audit_events",
    "evaluation_runs",
    "organizations",
    "outbox_events",
    "memberships",
    "workspaces",
    "entities",
    "papers",
    "projection_versions",
    "projects",
    "access_policies",
    "condition_sets",
    "conflict_assessments",
    "coverage_records",
    "dataset_versions",
    "entity_identifiers",
    "entity_merge_events",
    "evaluation_protocols",
    "human_reviews",
    "kg_nodes",
    "paper_authors",
    "paper_identifiers",
    "paper_versions",
    "project_members",
    "project_papers",
    "research_runs",
    "retrieval_runs",
    "document_assets",
    "hypotheses",
    "paper_institutions",
    "experiment_proposals",
    "ingestion_jobs",
    "parse_runs",
    "document_sections",
    "extraction_runs",
    "falsification_criteria",
    "claims",
    "document_figures",
    "document_tables",
    "experiments",
    "relationships",
    "research_questions",
    "claim_entities",
    "claim_relationships",
    "claim_reviews",
    "claim_versions",
    "source_spans",
    "claim_evidence",
    "conditions",
    "conflict_assessment_evidence",
    "entity_aliases",
    "entity_mentions",
    "evidence_annotations",
    "experiment_evidence",
    "paper_citations",
    "relationship_evidence",
    "research_question_evidence",
    "kg_edges",
    "paper_citation_mentions",
    "results",
    "experiment_baselines",
    "hypothesis_evidence",
    "result_evidence",
    "result_uncertainties",
)
