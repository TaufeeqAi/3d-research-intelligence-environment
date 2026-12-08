"""Ingestion pipeline.

Extends ingestion jobs, extraction runs, parse runs and the outbox for the ingestion worker, and
installs:

* the ingestion state machine of ontology §5.3 as a trigger;
* the two functions that let a worker find work across tenants, ``claim_ingestion_job`` and
  ``claim_outbox_events``, plus ``complete_outbox_event``. They are the only cross-tenant paths
  besides ``resolve_principal``, and they return identifiers and event envelopes only; the work
  itself is done in a tenant-scoped transaction under row-level security.

The column section was generated from app/infrastructure/postgres/tables and is kept verbatim.
Like 0002, this revision keeps its own frozen lists and never imports application code.

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-08
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0003'
down_revision: str | Sequence[str] | None = '0002'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

UNFINISHED = (
    "'UPLOADED', 'VALIDATING', 'PARSING', 'EXTRACTING', 'VERIFYING', 'PERSISTING', 'INDEXING', "
    "'NEEDS_REVIEW', 'RETRY_PENDING'"
)
READY = (
    "'UPLOADED', 'VALIDATING', 'PARSING', 'EXTRACTING', 'VERIFYING', 'PERSISTING', 'INDEXING', "
    "'RETRY_PENDING'"
)

# Ontology §5.3: (from, to). A manual retry moves a failed job to RETRY_PENDING, from where it
# resumes at the stage that failed.
STAGES = (
    "UPLOADED", "VALIDATING", "PARSING", "EXTRACTING", "VERIFYING", "PERSISTING", "INDEXING",
)  # fmt: skip
INTERRUPTIONS = ("FAILED", "NEEDS_REVIEW", "RETRY_PENDING", "CANCELLED")


def _transitions() -> list[tuple[str, str]]:
    pairs: list[tuple[str, str]] = []
    for index, stage in enumerate(STAGES):
        following = STAGES[index + 1] if index + 1 < len(STAGES) else "COMPLETED"
        pairs.append((stage, following))
        pairs.extend((stage, target) for target in INTERRUPTIONS)
    pairs.extend(("RETRY_PENDING", stage) for stage in STAGES[1:])
    pairs.extend([("RETRY_PENDING", "FAILED"), ("RETRY_PENDING", "CANCELLED")])
    pairs.extend([("NEEDS_REVIEW", "PERSISTING"), ("NEEDS_REVIEW", "CANCELLED")])
    pairs.append(("FAILED", "RETRY_PENDING"))
    return pairs


TRANSITIONS = tuple(_transitions())

IMMUTABLE_COLUMNS = {
    "ingestion_jobs": ("asset_id", "paper_version_id"),
    "extraction_runs": (
        "parse_run_id",
        "provider",
        "model_name",
        "model_version",
        "prompt_name",
        "prompt_version",
        "schema_name",
        "schema_version",
        "config_hash",
    ),
}


def _functions() -> str:
    values = ",\n      ".join(f"('{a}', '{b}')" for a, b in TRANSITIONS)
    return rf"""
-- Ontology §5.3. A job starts UPLOADED and moves only along listed transitions.
CREATE FUNCTION enforce_ingestion_transition() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'INSERT' THEN
    IF NEW.state <> 'UPLOADED' THEN
      RAISE EXCEPTION 'ingestion lifecycle: a job starts in UPLOADED, not %', NEW.state
        USING ERRCODE = 'check_violation';
    END IF;
  ELSIF NEW.state IS DISTINCT FROM OLD.state AND (OLD.state, NEW.state) NOT IN (
      {values})
  THEN
    RAISE EXCEPTION 'ingestion lifecycle: a job cannot move from % to %', OLD.state, NEW.state
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

-- Gives one ready ingestion job to a worker, across tenants, and leases it. Returns only the
-- identifiers the worker needs to open a tenant-scoped transaction for the job.
CREATE FUNCTION claim_ingestion_job(p_worker text, p_lease_seconds integer)
RETURNS TABLE (job_id uuid, job_tenant_id uuid, job_workspace_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  candidate record;
BEGIN
  SELECT j.id, j.tenant_id, j.workspace_id INTO candidate
  FROM ingestion_jobs j
  WHERE j.state IN ({READY})
    AND j.available_at <= now()
    AND (j.lease_expires_at IS NULL OR j.lease_expires_at < now())
  ORDER BY j.available_at, j.id
  LIMIT 1
  FOR UPDATE SKIP LOCKED;
  IF NOT FOUND THEN
    RETURN;
  END IF;
  UPDATE ingestion_jobs
  SET lease_owner = p_worker,
      lease_expires_at = now() + make_interval(secs => p_lease_seconds)
  WHERE id = candidate.id;
  job_id := candidate.id;
  job_tenant_id := candidate.tenant_id;
  job_workspace_id := candidate.workspace_id;
  RETURN NEXT;
END
$$;

-- Leases a batch of undelivered outbox events. Events of one aggregate are handed out in the
-- order they were written: an event waits while an earlier one of its aggregate is pending.
CREATE FUNCTION claim_outbox_events(p_worker text, p_limit integer, p_lease_seconds integer)
RETURNS SETOF outbox_events
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  WITH candidates AS (
    SELECT e.id
    FROM outbox_events e
    WHERE e.processed_at IS NULL
      AND (e.available_at IS NULL OR e.available_at <= now())
      AND (e.lease_expires_at IS NULL OR e.lease_expires_at < now())
      AND NOT EXISTS (
        SELECT 1 FROM outbox_events earlier
        WHERE earlier.tenant_id = e.tenant_id
          AND earlier.aggregate_id = e.aggregate_id
          AND earlier.processed_at IS NULL
          AND (earlier.created_at, earlier.id) < (e.created_at, e.id))
    ORDER BY e.created_at, e.id
    LIMIT p_limit
    FOR UPDATE SKIP LOCKED
  )
  UPDATE outbox_events o
  SET lease_owner = p_worker,
      lease_expires_at = now() + make_interval(secs => p_lease_seconds)
  FROM candidates c
  WHERE o.id = c.id
  RETURNING o.*
$$;

-- Records the outcome of one delivery by the worker that holds the lease. A failure is retried
-- later with exponential backoff, capped at one hour.
CREATE FUNCTION complete_outbox_event(p_id uuid, p_worker text, p_error text)
RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  IF p_error IS NULL THEN
    UPDATE outbox_events
    SET processed_at = now(), lease_owner = NULL, lease_expires_at = NULL, last_error = NULL
    WHERE id = p_id AND lease_owner = p_worker;
  ELSE
    UPDATE outbox_events
    SET attempts = attempts + 1,
        last_error = left(p_error, 2000),
        lease_owner = NULL,
        lease_expires_at = NULL,
        available_at = now() + make_interval(secs => least(30 * power(2, attempts), 3600))
    WHERE id = p_id AND lease_owner = p_worker;
  END IF;
END
$$;
"""


FUNCTION_SIGNATURES = (
    "complete_outbox_event(uuid, text, text)",
    "claim_outbox_events(text, integer, integer)",
    "claim_ingestion_job(text, integer)",
    "enforce_ingestion_transition()",
)


def _run(sql: str) -> None:
    """Execute SQL exactly as written (PL/pgSQL bodies contain % and several statements)."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _backfill() -> None:
    # Runs recorded before the hash existed get one over their recorded identity, so two such
    # runs are never mistaken for each other.
    # Finished runs are otherwise immutable (invariant I2); adding a derived column is the one
    # change made to them, inside this migration only.
    _run(
        "ALTER TABLE extraction_runs DISABLE TRIGGER extraction_runs_finished_immutable;"
        "UPDATE extraction_runs SET config_hash = encode(sha256(convert_to(concat_ws('|', "
        "'legacy', provider, model_name, coalesce(model_version, ''), prompt_name, "
        "prompt_version, schema_name, schema_version, id::text), 'UTF8')), 'hex') "
        "WHERE config_hash IS NULL;"
        "ALTER TABLE extraction_runs ENABLE TRIGGER extraction_runs_finished_immutable;"
        "UPDATE ingestion_jobs j SET paper_version_id = a.paper_version_id "
        "FROM document_assets a WHERE a.id = j.asset_id AND j.paper_version_id IS NULL;"
        "UPDATE ingestion_jobs SET available_at = created_at WHERE available_at IS NULL;"
        "UPDATE ingestion_jobs SET finished_at = updated_at "
        "WHERE state IN ('COMPLETED', 'FAILED', 'CANCELLED') AND finished_at IS NULL;"
    )
    op.alter_column('extraction_runs', 'config_hash', nullable=False)
    op.alter_column('ingestion_jobs', 'paper_version_id', nullable=False)
    op.alter_column('ingestion_jobs', 'available_at', nullable=False)


def upgrade() -> None:
    # ---------------------------------------------------------------- generated columns
    # Columns that are required from now on are added empty, filled for existing rows, and only
    # then made NOT NULL, so the revision also applies to a database that already holds data.
    op.add_column('extraction_runs', sa.Column('config_hash', sa.Text(), nullable=True))
    op.add_column('extraction_runs', sa.Column('report', postgresql.JSONB(astext_type=sa.Text()), nullable=True))
    op.add_column('extraction_runs', sa.Column('output_storage_key', sa.Text(), nullable=True))
    op.add_column('extraction_runs', sa.Column('updated_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False))
    op.add_column('extraction_runs', sa.Column('row_version', sa.Integer(), server_default=sa.text('1'), nullable=False))
    op.create_index('uq_extraction_runs_succeeded_config', 'extraction_runs', ['tenant_id', 'parse_run_id', 'config_hash'], unique=True, postgresql_where=sa.text("status = 'succeeded'"))
    op.add_column('ingestion_jobs', sa.Column('paper_version_id', sa.Uuid(), nullable=True))
    op.add_column('ingestion_jobs', sa.Column('stage_outputs', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column('ingestion_jobs', sa.Column('options', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'{}'::jsonb"), nullable=False))
    op.add_column('ingestion_jobs', sa.Column('available_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('ingestion_jobs', sa.Column('lease_owner', sa.Text(), nullable=True))
    op.add_column('ingestion_jobs', sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('ingestion_jobs', sa.Column('finished_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_ingestion_jobs_paper_version_id', 'ingestion_jobs', ['paper_version_id'], unique=False)
    op.create_index('ix_ingestion_jobs_ready', 'ingestion_jobs', ['available_at'], unique=False, postgresql_where=sa.text(f"state IN ({READY})"))
    op.create_index('uq_ingestion_jobs_unfinished_version', 'ingestion_jobs', ['tenant_id', 'paper_version_id'], unique=True, postgresql_where=sa.text(f"state IN ({UNFINISHED})"))
    op.create_foreign_key('fk_ingestion_jobs_paper_version_id', 'ingestion_jobs', 'paper_versions', ['tenant_id', 'workspace_id', 'paper_version_id'], ['tenant_id', 'workspace_id', 'id'])
    op.add_column('outbox_events', sa.Column('lease_owner', sa.Text(), nullable=True))
    op.add_column('outbox_events', sa.Column('lease_expires_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column('outbox_events', sa.Column('available_at', sa.DateTime(timezone=True), nullable=True))
    op.create_index('ix_outbox_events_aggregate_pending', 'outbox_events', ['tenant_id', 'aggregate_id', 'created_at'], unique=False, postgresql_where=sa.text('processed_at IS NULL'))
    op.add_column('parse_runs', sa.Column('page_count', sa.Integer(), nullable=True))
    _backfill()

    # -------------------------------------------------- check constraints (not autogenerated)
    op.create_check_constraint('ck_extraction_runs_config_hash_is_sha256', 'extraction_runs', "config_hash ~ '^[0-9a-f]{64}$'")
    op.create_check_constraint(op.f('ck_ingestion_jobs_lease_complete'), 'ingestion_jobs', '(lease_owner IS NULL) = (lease_expires_at IS NULL)')
    op.create_check_constraint(op.f('ck_ingestion_jobs_finished_at_matches_state'), 'ingestion_jobs', "(state IN ('COMPLETED', 'FAILED', 'CANCELLED')) = (finished_at IS NOT NULL)")
    op.create_check_constraint(op.f('ck_parse_runs_page_count_positive'), 'parse_runs', 'page_count IS NULL OR page_count > 0')

    # ------------------------------------------------------------------------- rules
    _run(_functions())
    _run(
        "CREATE TRIGGER extraction_runs_touch BEFORE UPDATE ON extraction_runs "
        "FOR EACH ROW EXECUTE FUNCTION touch_row();"
        "CREATE TRIGGER ingestion_jobs_state_transition BEFORE INSERT OR UPDATE ON ingestion_jobs "
        "FOR EACH ROW EXECUTE FUNCTION enforce_ingestion_transition();"
    )
    for table, columns in IMMUTABLE_COLUMNS.items():
        arguments = ", ".join(f"'{column}'" for column in columns)
        _run(
            f"CREATE TRIGGER {table}_immutable_columns BEFORE UPDATE ON {table} "
            f"FOR EACH ROW EXECUTE FUNCTION forbid_column_change({arguments});"
        )


def downgrade() -> None:
    for table in IMMUTABLE_COLUMNS:
        _run(f"DROP TRIGGER IF EXISTS {table}_immutable_columns ON {table};")
    _run("DROP TRIGGER IF EXISTS ingestion_jobs_state_transition ON ingestion_jobs;")
    _run("DROP TRIGGER IF EXISTS extraction_runs_touch ON extraction_runs;")
    for signature in FUNCTION_SIGNATURES:
        _run(f"DROP FUNCTION IF EXISTS {signature};")

    op.drop_constraint(op.f('ck_parse_runs_page_count_positive'), 'parse_runs', type_='check')
    op.drop_constraint(op.f('ck_ingestion_jobs_finished_at_matches_state'), 'ingestion_jobs', type_='check')
    op.drop_constraint(op.f('ck_ingestion_jobs_lease_complete'), 'ingestion_jobs', type_='check')
    op.drop_constraint('ck_extraction_runs_config_hash_is_sha256', 'extraction_runs', type_='check')

    op.drop_column('parse_runs', 'page_count')
    op.drop_index('ix_outbox_events_aggregate_pending', table_name='outbox_events', postgresql_where=sa.text('processed_at IS NULL'))
    op.drop_column('outbox_events', 'available_at')
    op.drop_column('outbox_events', 'lease_expires_at')
    op.drop_column('outbox_events', 'lease_owner')
    op.drop_constraint('fk_ingestion_jobs_paper_version_id', 'ingestion_jobs', type_='foreignkey')
    op.drop_index('uq_ingestion_jobs_unfinished_version', table_name='ingestion_jobs', postgresql_where=sa.text(f"state IN ({UNFINISHED})"))
    op.drop_index('ix_ingestion_jobs_ready', table_name='ingestion_jobs', postgresql_where=sa.text(f"state IN ({READY})"))
    op.drop_index('ix_ingestion_jobs_paper_version_id', table_name='ingestion_jobs')
    op.drop_column('ingestion_jobs', 'finished_at')
    op.drop_column('ingestion_jobs', 'lease_expires_at')
    op.drop_column('ingestion_jobs', 'lease_owner')
    op.drop_column('ingestion_jobs', 'available_at')
    op.drop_column('ingestion_jobs', 'options')
    op.drop_column('ingestion_jobs', 'stage_outputs')
    op.drop_column('ingestion_jobs', 'paper_version_id')
    op.drop_index('uq_extraction_runs_succeeded_config', table_name='extraction_runs', postgresql_where=sa.text("status = 'succeeded'"))
    op.drop_column('extraction_runs', 'row_version')
    op.drop_column('extraction_runs', 'updated_at')
    op.drop_column('extraction_runs', 'output_storage_key')
    op.drop_column('extraction_runs', 'report')
    op.drop_column('extraction_runs', 'config_hash')
