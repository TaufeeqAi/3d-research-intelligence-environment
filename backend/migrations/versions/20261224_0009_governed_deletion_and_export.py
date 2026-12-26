"""Governed deletion, exports and retention (ADR-031, SEC-DP-5, SEC-DP-6).

Evidence and history refuse UPDATE and DELETE, on purpose. This revision keeps that rule and adds
the one way around it:

* ``deletion_requests`` records who asked for which project, workspace or tenant to be deleted
  and when the grace period ends. It is also the record that survives the deletion, so it holds
  identifiers and counts only and nothing references it. ``data_exports`` records exports.
* ``purge_rows`` deletes the canonical rows of a request that is recorded, running and past its
  grace period, for the tenant of the current transaction only. While it works it holds a marker
  in ``purge_guard.sessions``, and the triggers let a DELETE through only when they find it. The
  application role has no access to the ``purge_guard`` schema, so it cannot write a marker; a
  session setting would not do, because any role may change one.
* ``purge_guard.targets`` says which rows belong to a project, a workspace or a tenant. It reads
  the table catalogue, so a new table with the ownership columns is covered without a change.
  What the columns cannot tell is listed in ``purge_guard.extra_rules``. The preview, the
  deletion and the final check all use this one list.
* A suspended workspace or project accepts no new work, whatever code asks for it.
* ``purge_audit_events`` applies the retention period to the audit trail. Only the schema owner
  may call it, and it refuses to touch recent events.
* The runtime role (the API and the workers) is granted by name the few functions it calls, and
  nobody else is. It may not delete from the two new tables. Nothing here relies on it being
  able to write tenants. The runtime roles are those that were granted INSERT on
  ``outbox_events``; the migration does not depend on how a deployment names them.

Revision ID: 0009
Revises: 0008
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = '0009'
down_revision: str | Sequence[str] | None = '0008'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _run(sql: str) -> None:
    """Execute SQL exactly as written (PL/pgSQL bodies contain % and several statements)."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


TABLES = r"""
CREATE TABLE deletion_requests (
  id uuid DEFAULT uuidv7() NOT NULL,
  tenant_id uuid NOT NULL,
  organization_id uuid,
  workspace_id uuid,
  project_id uuid,
  kind text NOT NULL,
  origin text DEFAULT 'user' NOT NULL,
  state text DEFAULT 'pending' NOT NULL,
  step text DEFAULT 'stop' NOT NULL,
  requested_by uuid,
  requested_at timestamptz DEFAULT now() NOT NULL,
  execute_after timestamptz NOT NULL,
  previous_status text NOT NULL,
  cancelled_by uuid,
  cancelled_at timestamptz,
  started_at timestamptz,
  finished_at timestamptz,
  counts jsonb DEFAULT '{}'::jsonb NOT NULL,
  attempts integer DEFAULT 0 NOT NULL,
  last_error text,
  available_at timestamptz DEFAULT now() NOT NULL,
  lease_owner text,
  lease_expires_at timestamptz,
  ledger_at timestamptz,
  CONSTRAINT pk_deletion_requests PRIMARY KEY (id),
  CONSTRAINT ck_deletion_requests_kind_valid
    CHECK (kind IN ('project', 'workspace', 'tenant')),
  CONSTRAINT ck_deletion_requests_origin_valid
    CHECK (origin IN ('user', 'operator', 'reapply')),
  CONSTRAINT ck_deletion_requests_state_valid
    CHECK (state IN ('pending', 'cancelled', 'running', 'completed')),
  CONSTRAINT ck_deletion_requests_step_valid
    CHECK (step IN ('stop', 'files', 'vectors', 'rows', 'verify')),
  CONSTRAINT ck_deletion_requests_previous_status_valid
    CHECK (previous_status IN ('active', 'suspended', 'archived')),
  CONSTRAINT ck_deletion_requests_target_matches_kind CHECK (
    (kind = 'tenant' AND workspace_id IS NULL AND project_id IS NULL)
    OR (kind = 'workspace' AND workspace_id IS NOT NULL AND project_id IS NULL)
    OR (kind = 'project' AND workspace_id IS NOT NULL AND project_id IS NOT NULL)),
  CONSTRAINT ck_deletion_requests_user_request_has_user
    CHECK ((origin = 'user') = (requested_by IS NOT NULL)),
  CONSTRAINT ck_deletion_requests_grace_not_negative CHECK (execute_after >= requested_at),
  CONSTRAINT ck_deletion_requests_lease_complete
    CHECK ((lease_owner IS NULL) = (lease_expires_at IS NULL)),
  CONSTRAINT ck_deletion_requests_cancelled_has_time
    CHECK ((state = 'cancelled') = (cancelled_at IS NOT NULL)),
  CONSTRAINT ck_deletion_requests_completed_has_time
    CHECK ((state = 'completed') = (finished_at IS NOT NULL)),
  CONSTRAINT ck_deletion_requests_attempts_not_negative CHECK (attempts >= 0)
);
CREATE UNIQUE INDEX uq_deletion_requests_active_target
  ON deletion_requests (tenant_id, kind, COALESCE(project_id, workspace_id, tenant_id))
  WHERE state IN ('pending', 'running');
CREATE INDEX ix_deletion_requests_open ON deletion_requests (available_at)
  WHERE state IN ('pending', 'running') OR ledger_at IS NULL;
CREATE INDEX ix_deletion_requests_workspace_id ON deletion_requests (workspace_id);

CREATE TABLE data_exports (
  id uuid DEFAULT uuidv7() NOT NULL,
  tenant_id uuid NOT NULL,
  workspace_id uuid NOT NULL,
  project_id uuid,
  state text DEFAULT 'requested' NOT NULL,
  counts jsonb DEFAULT '{}'::jsonb NOT NULL,
  missing_files integer DEFAULT 0 NOT NULL,
  sha256 text,
  size_bytes bigint,
  error text,
  attempts integer DEFAULT 0 NOT NULL,
  available_at timestamptz NOT NULL,
  lease_owner text,
  lease_expires_at timestamptz,
  finished_at timestamptz,
  expires_at timestamptz,
  created_at timestamptz DEFAULT now() NOT NULL,
  created_by uuid,
  updated_at timestamptz DEFAULT now() NOT NULL,
  row_version integer DEFAULT 1 NOT NULL,
  CONSTRAINT pk_data_exports PRIMARY KEY (id),
  CONSTRAINT ck_data_exports_state_valid
    CHECK (state IN ('requested', 'running', 'ready', 'failed', 'expired')),
  CONSTRAINT ck_data_exports_sha256_is_sha256 CHECK (sha256 ~ '^[0-9a-f]{64}$'),
  CONSTRAINT ck_data_exports_lease_complete
    CHECK ((lease_owner IS NULL) = (lease_expires_at IS NULL)),
  CONSTRAINT ck_data_exports_ready_is_complete CHECK (
    state <> 'ready' OR (sha256 IS NOT NULL AND size_bytes IS NOT NULL
      AND finished_at IS NOT NULL AND expires_at IS NOT NULL)),
  CONSTRAINT ck_data_exports_failed_has_error CHECK ((state = 'failed') = (error IS NOT NULL)),
  CONSTRAINT ck_data_exports_numbers_not_negative CHECK (missing_files >= 0 AND attempts >= 0),
  CONSTRAINT fk_data_exports_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id),
  CONSTRAINT fk_data_exports_workspace_id
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id),
  CONSTRAINT fk_data_exports_project_id FOREIGN KEY (tenant_id, workspace_id, project_id)
    REFERENCES projects (tenant_id, workspace_id, id),
  CONSTRAINT fk_data_exports_created_by
    FOREIGN KEY (tenant_id, created_by) REFERENCES users (tenant_id, id),
  CONSTRAINT uq_data_exports_scope UNIQUE (tenant_id, workspace_id, id)
);
CREATE INDEX ix_data_exports_project_id ON data_exports (project_id);
CREATE UNIQUE INDEX uq_data_exports_unfinished
  ON data_exports (tenant_id, workspace_id, COALESCE(project_id, workspace_id))
  WHERE state IN ('requested', 'running');
CREATE INDEX ix_data_exports_open ON data_exports (available_at)
  WHERE state IN ('requested', 'running', 'ready');
CREATE TRIGGER data_exports_touch BEFORE UPDATE ON data_exports
  FOR EACH ROW EXECUTE FUNCTION touch_row();
ALTER TABLE data_exports ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON data_exports
  USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

-- Out of reach of the application role: no privilege on the schema is granted to anyone.
CREATE SCHEMA purge_guard;
REVOKE ALL ON SCHEMA purge_guard FROM PUBLIC;

-- One row while purge_rows or purge_audit_events runs, removed before it returns. It is never
-- visible to another transaction, and the transaction's own id is part of the key, so a marker
-- can never vouch for a statement it was not written for.
CREATE TABLE purge_guard.sessions (
  transaction_id xid8 PRIMARY KEY,
  -- The tenant whose rows may be deleted; NULL while retention is applied.
  tenant_id uuid,
  -- The rows whose audit summaries may be cleared: a workspace, or one project of it.
  workspace_id uuid,
  project_id uuid,
  -- Set while retention is applied: only audit events older than this may be deleted.
  audit_before timestamptz,
  CHECK ((tenant_id IS NULL) <> (audit_before IS NULL))
);

-- Rows that belong to a target although their ownership columns do not say so. A rule replaces
-- the rule derived from the columns of the same table. $1, $2 and $3 are the tenant, the
-- workspace and the project. "reads" names the tables the predicate looks into: their rows must
-- still be there, so this table is emptied before them.
CREATE TABLE purge_guard.extra_rules (
  kind text NOT NULL CHECK (kind IN ('project', 'workspace')),
  table_name text NOT NULL,
  predicate text NOT NULL,
  reads text[] NOT NULL DEFAULT '{}',
  PRIMARY KEY (kind, table_name)
);
REVOKE ALL ON ALL TABLES IN SCHEMA purge_guard FROM PUBLIC;
"""

_SCOPE = 'tenant_id = $1 AND workspace_id = $2'


def _of_project(column: str, owner: str) -> str:
    """Rows without a project of their own that hang on a row the project owns."""
    return (
        f'{_SCOPE} AND {column} IN '
        f'(SELECT id FROM public.{owner} WHERE {_SCOPE} AND project_id = $3)'
    )


# Records a project owns that other tables name by type and identifier, without a foreign key.
_TYPED_OWNERS = {
    'claim': 'claims',
    'conflict_assessment': 'conflict_assessments',
    'hypothesis': 'hypotheses',
    'experiment_proposal': 'experiment_proposals',
}


def _names_project_record(type_column: str, id_column: str) -> str:
    return ' OR '.join(
        f"({type_column} = '{kind}' AND {id_column} IN "
        f'(SELECT id FROM public.{table} WHERE {_SCOPE} AND project_id = $3))'
        for kind, table in _TYPED_OWNERS.items()
    )


_ABOUT_PROJECT = (
    f"{_SCOPE} AND ({_names_project_record('subject_type', 'subject_id')}"
    f" OR {_names_project_record('object_type', 'object_id')})"
)
_RELATIONSHIPS = f'(SELECT id FROM public.relationships WHERE {_ABOUT_PROJECT})'
_OWNERS = tuple(_TYPED_OWNERS.values())

# (kind, table, predicate, tables the predicate reads)
EXTRA_RULES: tuple[tuple[str, str, str, tuple[str, ...]], ...] = (
    ('project', 'claim_versions', _of_project('claim_id', 'claims'), ('claims',)),
    ('project', 'claim_evidence', _of_project('claim_id', 'claims'), ('claims',)),
    ('project', 'claim_entities', _of_project('claim_id', 'claims'), ('claims',)),
    ('project', 'claim_reviews', _of_project('claim_id', 'claims'), ('claims',)),
    (
        'project',
        'claim_relationships',
        f"{_SCOPE} AND (claim_id IN (SELECT id FROM public.claims WHERE {_SCOPE} "
        f'AND project_id = $3) OR relationship_id IN {_RELATIONSHIPS})',
        ('relationships', *_OWNERS),
    ),
    ('project', 'conditions', _of_project('condition_set_id', 'condition_sets'),
     ('condition_sets',)),
    (
        'project',
        'human_reviews',
        f"{_SCOPE} AND (project_id = $3 OR {_names_project_record('object_type', 'object_id')})",
        _OWNERS,
    ),
    # A relationship is a record of the workspace, unless one of its ends goes with the project.
    ('project', 'relationships', _ABOUT_PROJECT, _OWNERS),
    ('project', 'relationship_evidence', f'{_SCOPE} AND relationship_id IN {_RELATIONSHIPS}',
     ('relationships', *_OWNERS)),
    ('project', 'kg_edges', f'{_SCOPE} AND relationship_id IN {_RELATIONSHIPS}',
     ('relationships', *_OWNERS)),
    ('project', 'outbox_events', f"{_SCOPE} AND payload ->> 'project_id' = $3::text", ()),
    ('project', 'evaluation_runs', "tenant_id = $1 AND inputs ->> 'project_id' = $3::text", ()),
    # An evaluation names what it ran on in its inputs only, by the workspace or by a project.
    (
        'workspace',
        'evaluation_runs',
        "tenant_id = $1 AND (inputs ->> 'workspace_id' = $2::text OR inputs ->> 'project_id' IN "
        f'(SELECT id::text FROM public.projects WHERE {_SCOPE}))',
        ('projects',),
    ),
)

FUNCTIONS = r"""
-- True while purge_rows is deleting rows of this tenant in the current transaction. Anyone may
-- ask; only purge_rows can make the answer true. VOLATILE, so it sees a marker written earlier
-- in the same transaction.
CREATE FUNCTION purge_active(p_tenant uuid) RETURNS boolean
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT EXISTS (
    SELECT 1 FROM purge_guard.sessions s
    WHERE s.transaction_id = pg_current_xact_id() AND s.tenant_id = p_tenant)
$$;

CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF TG_OP = 'DELETE' AND public.purge_active(OLD.tenant_id) THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION 'invariant I2: % on % is not allowed, the record is immutable',
    TG_OP, TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$$;

-- Like forbid_change, for a table whose own rules decide about INSERT and UPDATE.
-- Argument: the message.
CREATE FUNCTION forbid_delete() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  IF public.purge_active(OLD.tenant_id) THEN
    RETURN OLD;
  END IF;
  RAISE EXCEPTION '%', TG_ARGV[0] USING ERRCODE = 'check_violation';
END
$$;

-- The audit trail. Two things may happen to an event, each only inside its own function: a
-- deletion clears the summaries of a deleted project or workspace (who did what and when
-- stays), and retention removes events that are old enough. A tenant takes its events with it.
CREATE FUNCTION protect_audit_event() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  marker purge_guard.sessions%ROWTYPE;
BEGIN
  SELECT * INTO marker FROM purge_guard.sessions
  WHERE transaction_id = pg_current_xact_id();
  IF FOUND THEN
    IF TG_OP = 'DELETE' AND (OLD.created_at < marker.audit_before
       OR (marker.tenant_id = OLD.tenant_id AND marker.workspace_id IS NULL)) THEN
      RETURN OLD;
    END IF;
    IF TG_OP = 'UPDATE' AND marker.tenant_id = OLD.tenant_id
       AND marker.workspace_id = OLD.workspace_id
       AND (marker.project_id IS NULL OR marker.project_id = OLD.project_id)
       AND NEW.before_summary IS NULL AND NEW.after_summary IS NULL
       AND to_jsonb(NEW) - 'before_summary' - 'after_summary'
           = to_jsonb(OLD) - 'before_summary' - 'after_summary' THEN
      RETURN NEW;
    END IF;
  END IF;
  RAISE EXCEPTION 'invariant I2: % on % is not allowed, the record is immutable',
    TG_OP, TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$$;

-- The rows of a target: every table, and the predicate that selects them. "whole" marks a table
-- that references itself, and tables that reference each other share a "batch": both must lose
-- all their rows in one statement. Batches are emptied in order, referencing tables first.
CREATE FUNCTION purge_guard.targets(p_kind text)
RETURNS TABLE (batch bigint, whole boolean, target text, predicate text)
LANGUAGE sql STABLE SET search_path = pg_catalog, pg_temp
AS $$
  WITH RECURSIVE owned AS (
    SELECT c.oid, c.relname::text AS name,
           bool_or(a.attname = 'workspace_id') AS has_workspace,
           bool_or(a.attname = 'project_id') AS has_project
    FROM pg_class c JOIN pg_attribute a ON a.attrelid = c.oid
    WHERE c.relkind IN ('r', 'p') AND NOT c.relispartition
      AND c.relnamespace = 'public'::regnamespace
      AND a.attnum > 0 AND NOT a.attisdropped
      -- The request itself is what survives.
      AND c.relname <> 'deletion_requests'
    GROUP BY c.oid, c.relname
    HAVING bool_or(a.attname = 'tenant_id')
  ),
  derived AS (
    SELECT o.name,
      CASE p_kind
        WHEN 'tenant' THEN 'tenant_id = $1'
        WHEN 'workspace' THEN 'tenant_id = $1 AND workspace_id = $2'
        ELSE 'tenant_id = $1 AND workspace_id = $2 AND project_id = $3'
      END AS predicate
    FROM owned o
    WHERE p_kind = 'tenant'
       -- Audit events outlive a project or a workspace, without their summaries.
       OR (p_kind = 'workspace' AND o.has_workspace AND o.name <> 'audit_events')
       OR (p_kind = 'project' AND o.has_project AND o.name <> 'audit_events')
    UNION ALL
    SELECT 'tenants', 'id = $1' WHERE p_kind = 'tenant'
    UNION ALL
    SELECT 'workspaces', 'tenant_id = $1 AND id = $2' WHERE p_kind = 'workspace'
    UNION ALL
    SELECT 'projects', 'tenant_id = $1 AND workspace_id = $2 AND id = $3'
    WHERE p_kind = 'project'
  ),
  chosen AS (
    SELECT r.table_name AS name, r.predicate, r.reads
    FROM purge_guard.extra_rules r WHERE r.kind = p_kind
    UNION ALL
    SELECT d.name, d.predicate, '{}'::text[] FROM derived d
    WHERE NOT EXISTS (SELECT 1 FROM purge_guard.extra_rules r
                      WHERE r.kind = p_kind AND r.table_name = d.name)
  ),
  edges AS (
    -- "source" must be emptied before "needed".
    SELECT source.relname::text AS source, needed.relname::text AS needed
    FROM pg_constraint k
    JOIN pg_class source ON source.oid = k.conrelid
    JOIN pg_class needed ON needed.oid = k.confrelid
    WHERE k.contype = 'f' AND k.connamespace = 'public'::regnamespace
    UNION
    SELECT c.name, unnest(c.reads) FROM chosen c
  ),
  reach AS (
    SELECT e.source, e.needed FROM edges e
    WHERE e.source IN (SELECT name FROM chosen) AND e.needed IN (SELECT name FROM chosen)
    UNION
    SELECT r.source, e.needed FROM reach r JOIN edges e ON e.source = r.needed
    WHERE e.needed IN (SELECT name FROM chosen)
  ),
  ranked AS (
    SELECT c.name, c.predicate,
      (SELECT count(*) FROM reach r WHERE r.needed = c.name AND r.source <> c.name) AS before,
      EXISTS (SELECT 1 FROM reach r WHERE r.source = c.name AND r.needed = c.name) AS cyclic,
      -- Tables on one cycle reach each other; the first of them names the group.
      LEAST(c.name, (SELECT min(r.needed) FROM reach r
                     WHERE r.source = c.name AND EXISTS (
                       SELECT 1 FROM reach back
                       WHERE back.source = r.needed AND back.needed = c.name))) AS cycle
    FROM chosen c
  ),
  groups AS (
    SELECT g.cycle, row_number() OVER (ORDER BY min(g.before), g.cycle) AS batch
    FROM ranked g GROUP BY g.cycle
  )
  SELECT g.batch, r.cyclic, r.name, r.predicate
  FROM ranked r JOIN groups g ON g.cycle = r.cycle
$$;

-- How many rows of each table a deletion would remove now, for the caller's own tenant.
CREATE FUNCTION deletion_preview(p_kind text, p_workspace uuid, p_project uuid)
RETURNS TABLE (table_name text, row_count bigint)
LANGUAGE plpgsql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  item record;
BEGIN
  IF app_current_tenant() IS NULL THEN
    RAISE EXCEPTION 'a deletion preview needs a tenant' USING ERRCODE = 'insufficient_privilege';
  END IF;
  FOR item IN SELECT t.target, t.predicate FROM purge_guard.targets(p_kind) t ORDER BY t.target
  LOOP
    EXECUTE format('SELECT count(*) FROM public.%I WHERE %s', item.target, item.predicate)
    INTO row_count USING app_current_tenant(), p_workspace, p_project;
    table_name := item.target;
    RETURN NEXT;
  END LOOP;
END
$$;

-- What a request still has to remove: rows per table, and audit events with a summary.
CREATE FUNCTION purge_remaining(p_request uuid) RETURNS jsonb
LANGUAGE plpgsql STABLE SET search_path = public, pg_temp
AS $$
DECLARE
  request deletion_requests%ROWTYPE;
  remaining jsonb;
  summaries bigint := 0;
BEGIN
  SELECT * INTO request FROM deletion_requests
  WHERE id = p_request AND tenant_id = app_current_tenant();
  IF NOT FOUND THEN
    RAISE EXCEPTION 'there is no such deletion request in this tenant'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  SELECT coalesce(jsonb_object_agg(p.table_name, p.row_count), '{}'::jsonb) INTO remaining
  FROM deletion_preview(request.kind, request.workspace_id, request.project_id) p
  WHERE p.row_count > 0;
  IF request.kind <> 'tenant' THEN
    SELECT count(*) INTO summaries FROM audit_events e
    WHERE e.tenant_id = request.tenant_id AND e.workspace_id = request.workspace_id
      AND (request.project_id IS NULL OR e.project_id = request.project_id)
      AND e.object_type <> 'deletion_request'
      AND (e.before_summary IS NOT NULL OR e.after_summary IS NOT NULL);
  END IF;
  IF summaries > 0 THEN
    remaining := remaining || jsonb_build_object('audit_summaries', summaries);
  END IF;
  RETURN remaining;
END
$$;

-- The only way to delete evidence and history. Deletes up to about p_limit rows of one request
-- and says whether everything is gone; the caller repeats it, each time in a transaction of its
-- own. It trusts nothing the caller says: the tenant comes from the transaction, and the
-- target, the approval and the time come from the recorded request.
CREATE FUNCTION purge_rows(p_request uuid, p_limit integer) RETURNS jsonb
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  request deletion_requests%ROWTYPE;
  budget bigint := p_limit;
  removed bigint;
  deleted jsonb := '{}'::jsonb;
  part record;
  counted jsonb;
  finished boolean := true;
BEGIN
  IF p_limit IS NULL OR p_limit < 1 THEN
    RAISE EXCEPTION 'the limit must be positive' USING ERRCODE = 'check_violation';
  END IF;
  SELECT * INTO request FROM deletion_requests
  WHERE id = p_request AND tenant_id = app_current_tenant()
  FOR UPDATE;
  IF NOT FOUND THEN
    RAISE EXCEPTION 'there is no such deletion request in this tenant'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  IF request.state <> 'running' OR request.step <> 'rows' OR request.execute_after > now() THEN
    RAISE EXCEPTION 'deletion request % is not at the step that deletes rows', p_request
      USING ERRCODE = 'insufficient_privilege';
  END IF;

  INSERT INTO purge_guard.sessions (transaction_id, tenant_id, workspace_id, project_id)
  VALUES (pg_current_xact_id(), request.tenant_id, request.workspace_id, request.project_id);

  IF request.kind <> 'tenant' THEN
    UPDATE audit_events SET before_summary = NULL, after_summary = NULL
    WHERE id = ANY (ARRAY(
      SELECT e.id FROM audit_events e
      WHERE e.tenant_id = request.tenant_id AND e.workspace_id = request.workspace_id
        AND (request.project_id IS NULL OR e.project_id = request.project_id)
        AND e.object_type <> 'deletion_request'
        AND (e.before_summary IS NOT NULL OR e.after_summary IS NOT NULL)
      LIMIT budget));
    GET DIAGNOSTICS removed = ROW_COUNT;
    IF removed > 0 THEN
      deleted := deleted || jsonb_build_object('audit_summaries', removed);
      budget := budget - removed;
    END IF;
  END IF;

  FOR part IN
    SELECT t.batch, bool_or(t.whole) AS whole, array_agg(t.target ORDER BY t.target) AS targets,
           array_agg(t.predicate ORDER BY t.target) AS predicates
    FROM purge_guard.targets(request.kind) t GROUP BY t.batch ORDER BY t.batch
  LOOP
    IF budget <= 0 THEN
      finished := false;
      EXIT;
    END IF;
    IF part.whole THEN
      EXECUTE (
        SELECT 'WITH ' || string_agg(
                 format('d%s AS (DELETE FROM public.%I WHERE %s RETURNING 1)',
                        n, part.targets[n], part.predicates[n]), ', ' ORDER BY n)
               || ' SELECT jsonb_build_object('
               || string_agg(format('%L, (SELECT count(*) FROM d%s)', part.targets[n], n), ', ')
               || ')'
        FROM generate_subscripts(part.targets, 1) n)
      INTO counted USING request.tenant_id, request.workspace_id, request.project_id;
    ELSE
      EXECUTE format(
        'DELETE FROM public.%1$I WHERE ctid = ANY (ARRAY('
        'SELECT ctid FROM public.%1$I WHERE %2$s LIMIT %3$s))',
        part.targets[1], part.predicates[1], budget)
      USING request.tenant_id, request.workspace_id, request.project_id;
      GET DIAGNOSTICS removed = ROW_COUNT;
      counted := jsonb_build_object(part.targets[1], removed);
    END IF;
    SELECT deleted || coalesce(jsonb_object_agg(c.key, c.value), '{}'::jsonb),
           budget - coalesce(sum(c.value::bigint), 0)
    INTO deleted, budget
    FROM jsonb_each(counted) c WHERE c.value::bigint > 0;
  END LOOP;

  DELETE FROM purge_guard.sessions WHERE transaction_id = pg_current_xact_id();
  RETURN jsonb_build_object('deleted', deleted, 'finished', finished);
END
$$;

-- Closes the target of a deletion that has begun to new work, once more: an operator may have
-- opened it since, or it came back with a backup. The worker cannot do this itself for a tenant,
-- because who may sign in is not its decision.
CREATE FUNCTION suspend_deletion_target(p_request uuid) RETURNS void
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  request deletion_requests%ROWTYPE;
BEGIN
  SELECT * INTO request FROM deletion_requests
  WHERE id = p_request AND tenant_id = app_current_tenant() AND state = 'running';
  IF NOT FOUND THEN
    RAISE EXCEPTION 'there is no such running deletion in this tenant'
      USING ERRCODE = 'insufficient_privilege';
  END IF;
  CASE request.kind
    WHEN 'project' THEN
      UPDATE projects SET status = 'suspended'
      WHERE tenant_id = request.tenant_id AND workspace_id = request.workspace_id
        AND id = request.project_id AND status <> 'suspended';
    WHEN 'workspace' THEN
      UPDATE workspaces SET status = 'suspended'
      WHERE tenant_id = request.tenant_id AND id = request.workspace_id AND status <> 'suspended';
    WHEN 'tenant' THEN
      UPDATE tenants SET status = 'suspended'
      WHERE id = request.tenant_id AND status <> 'suspended';
  END CASE;
END
$$;

-- Whether this person may ask for this deletion: the organization's administrators, and for a
-- project also its workspace owners. The API checks the same rule first.
CREATE FUNCTION deletion_request_allowed(
  p_tenant uuid, p_organization uuid, p_workspace uuid, p_project uuid, p_kind text, p_user uuid)
RETURNS boolean
LANGUAGE sql STABLE SET search_path = public, pg_temp
AS $$
  SELECT EXISTS (
    SELECT 1
    FROM workspaces w
    JOIN memberships m ON m.tenant_id = w.tenant_id AND m.organization_id = w.organization_id
    JOIN users u ON u.tenant_id = m.tenant_id AND u.id = m.user_id
    WHERE p_tenant = app_current_tenant()
      AND w.tenant_id = p_tenant AND w.id = p_workspace AND w.organization_id = p_organization
      AND m.user_id = p_user AND u.status = 'active'
      AND (m.role = 'org_admin' OR (p_kind = 'project' AND m.role = 'workspace_owner'))
      AND (p_kind = 'workspace' OR (p_kind = 'project' AND EXISTS (
        SELECT 1 FROM projects p
        WHERE p.tenant_id = p_tenant AND p.workspace_id = p_workspace AND p.id = p_project))))
$$;

-- The life of a deletion request. Its target, its approval and its grace period are fixed when
-- it is made; it completes only when none of the target's rows are left; it is never deleted.
CREATE FUNCTION enforce_deletion_request() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp
AS $$
DECLARE
  steps CONSTANT text[] := ARRAY['stop', 'files', 'vectors', 'rows', 'verify'];
  remaining jsonb;
BEGIN
  IF TG_OP = 'DELETE' THEN
    RAISE EXCEPTION 'deletion requests are the record of a deletion and are never deleted'
      USING ERRCODE = 'check_violation';
  END IF;
  IF TG_OP = 'INSERT' THEN
    -- The application records what people ask for, for a project or a workspace; a tenant is
    -- deleted by an operator, who works as the owner of the table. A row of another tenant is
    -- left to the policy, which refuses it whoever asks.
    IF row_security_active('public.deletion_requests')
       AND NEW.tenant_id = app_current_tenant()
       AND (NEW.origin = 'user' AND NEW.kind IN ('project', 'workspace')
            AND deletion_request_allowed(NEW.tenant_id, NEW.organization_id, NEW.workspace_id,
                                         NEW.project_id, NEW.kind, NEW.requested_by)) IS NOT TRUE
    THEN
      RAISE EXCEPTION 'this person may not ask for this deletion'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.state <> 'pending' OR NEW.step <> 'stop' OR NEW.counts <> '{}'::jsonb
       OR NEW.lease_owner IS NOT NULL OR NEW.started_at IS NOT NULL OR NEW.ledger_at IS NOT NULL
    THEN
      RAISE EXCEPTION 'a deletion request starts pending' USING ERRCODE = 'check_violation';
    END IF;
    -- The grace period runs on this server's clock and starts now, whatever the caller says.
    NEW.execute_after := now() + greatest(NEW.execute_after - NEW.requested_at, interval '0');
    NEW.requested_at := now();
    RETURN NEW;
  END IF;
  IF ROW(NEW.id, NEW.tenant_id, NEW.organization_id, NEW.workspace_id, NEW.project_id, NEW.kind,
         NEW.origin, NEW.requested_by, NEW.requested_at, NEW.execute_after, NEW.previous_status)
     IS DISTINCT FROM
     ROW(OLD.id, OLD.tenant_id, OLD.organization_id, OLD.workspace_id, OLD.project_id, OLD.kind,
         OLD.origin, OLD.requested_by, OLD.requested_at, OLD.execute_after, OLD.previous_status)
  THEN
    RAISE EXCEPTION 'the target and approval of a deletion request cannot change'
      USING ERRCODE = 'check_violation';
  END IF;
  IF OLD.state IN ('cancelled', 'completed') AND
     ROW(NEW.state, NEW.step, NEW.counts, NEW.cancelled_by, NEW.cancelled_at, NEW.started_at,
         NEW.finished_at)
     IS DISTINCT FROM
     ROW(OLD.state, OLD.step, OLD.counts, OLD.cancelled_by, OLD.cancelled_at, OLD.started_at,
         OLD.finished_at)
  THEN
    RAISE EXCEPTION 'deletion request % is % and cannot change', OLD.id, OLD.state
      USING ERRCODE = 'check_violation';
  END IF;
  IF NEW.state <> OLD.state THEN
    IF (OLD.state, NEW.state) NOT IN
       (('pending', 'cancelled'), ('pending', 'running'), ('running', 'completed')) THEN
      RAISE EXCEPTION 'a deletion request cannot move from % to %', OLD.state, NEW.state
        USING ERRCODE = 'check_violation';
    END IF;
    -- An operator asked for it, so only an operator may call it off.
    IF NEW.state = 'cancelled' AND OLD.kind = 'tenant'
       AND row_security_active('public.deletion_requests') THEN
      RAISE EXCEPTION 'the deletion of a tenant can be cancelled by an operator only'
        USING ERRCODE = 'insufficient_privilege';
    END IF;
    IF NEW.state = 'running' AND OLD.execute_after > now() THEN
      RAISE EXCEPTION 'the grace period of deletion request % has not ended', OLD.id
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  IF NEW.step <> OLD.step AND (OLD.state <> 'running' OR
     array_position(steps, NEW.step) <> array_position(steps, OLD.step) + 1) THEN
    RAISE EXCEPTION 'a deletion request cannot move from step % to %', OLD.step, NEW.step
      USING ERRCODE = 'check_violation';
  END IF;
  -- The rows step ends, and the request completes, only when nothing is left.
  IF (OLD.step = 'rows' AND NEW.step = 'verify')
     OR (NEW.state = 'completed' AND OLD.state <> 'completed') THEN
    IF NEW.step <> 'verify' THEN
      RAISE EXCEPTION 'deletion request % has steps left', OLD.id
        USING ERRCODE = 'check_violation';
    END IF;
    remaining := purge_remaining(OLD.id);
    IF remaining <> '{}'::jsonb THEN
      RAISE EXCEPTION 'deletion request % still has rows: %', OLD.id, remaining
        USING ERRCODE = 'check_violation';
    END IF;
  END IF;
  RETURN NEW;
END
$$;

-- A suspended workspace or project accepts no new work (step 1 of a deletion). Work that was
-- running may finish or be cancelled; nothing starts. It looks with the caller's rights, so it
-- tells nobody how a workspace of another tenant stands.
CREATE FUNCTION refuse_suspended_scope() RETURNS trigger
LANGUAGE plpgsql SET search_path = public, pg_temp
AS $$
DECLARE
  project uuid := (to_jsonb(NEW) ->> 'project_id')::uuid;
BEGIN
  IF EXISTS (SELECT 1 FROM workspaces w
             WHERE w.tenant_id = NEW.tenant_id AND w.id = NEW.workspace_id
               AND w.status = 'suspended') THEN
    RAISE EXCEPTION 'this workspace is suspended and accepts no new work'
      USING ERRCODE = 'check_violation';
  END IF;
  IF project IS NOT NULL AND EXISTS (
    SELECT 1 FROM projects p
    WHERE p.tenant_id = NEW.tenant_id AND p.id = project AND p.status = 'suspended') THEN
    RAISE EXCEPTION 'this project is suspended and accepts no new work'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

-- Hands one due piece of lifecycle work to a worker, across tenants, and leases it. Returns only
-- the identifiers the worker needs to open a tenant-scoped transaction for it.
CREATE FUNCTION claim_lifecycle_work(p_worker text, p_lease_seconds integer)
RETURNS TABLE (work_kind text, work_id uuid, work_tenant_id uuid)
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  lease timestamptz := now() + make_interval(secs => p_lease_seconds);
BEGIN
  SELECT d.id, d.tenant_id INTO work_id, work_tenant_id
  FROM deletion_requests d
  WHERE ((d.state = 'pending' AND d.execute_after <= now()) OR d.state = 'running'
         -- A cancelled request is still to be written to the ledger.
         OR (d.state = 'cancelled' AND d.ledger_at IS NULL))
    AND d.available_at <= now()
    AND (d.lease_expires_at IS NULL OR d.lease_expires_at < now())
  ORDER BY d.available_at, d.id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF FOUND THEN
    UPDATE deletion_requests SET lease_owner = p_worker, lease_expires_at = lease
    WHERE id = work_id;
    work_kind := 'deletion';
    RETURN NEXT;
    RETURN;
  END IF;
  SELECT e.id, e.tenant_id, CASE e.state WHEN 'ready' THEN 'export_expiry' ELSE 'export' END
  INTO work_id, work_tenant_id, work_kind
  FROM data_exports e
  WHERE (e.state IN ('requested', 'running') OR (e.state = 'ready' AND e.expires_at <= now()))
    AND e.available_at <= now()
    AND (e.lease_expires_at IS NULL OR e.lease_expires_at < now())
  ORDER BY e.available_at, e.id LIMIT 1 FOR UPDATE SKIP LOCKED;
  IF FOUND THEN
    UPDATE data_exports SET lease_owner = p_worker, lease_expires_at = lease WHERE id = work_id;
    RETURN NEXT;
  END IF;
END
$$;

-- Removes audit events older than a point in time, for the operator's retention command. The
-- last 90 days cannot be removed, whatever is asked: a mistaken setting must not erase the
-- trail of what just happened.
CREATE FUNCTION purge_audit_events(p_before timestamptz, p_limit integer)
RETURNS TABLE (event_tenant_id uuid, removed bigint)
LANGUAGE plpgsql VOLATILE SET search_path = public, pg_temp
AS $$
BEGIN
  IF p_before IS NULL OR p_before > now() - interval '90 days' THEN
    RAISE EXCEPTION 'audit events of the last 90 days are always kept'
      USING ERRCODE = 'check_violation';
  END IF;
  INSERT INTO purge_guard.sessions (transaction_id, audit_before)
  VALUES (pg_current_xact_id(), p_before);
  RETURN QUERY
    WITH gone AS (
      DELETE FROM audit_events WHERE id = ANY (ARRAY(
        SELECT e.id FROM audit_events e WHERE e.created_at < p_before LIMIT p_limit))
      RETURNING tenant_id)
    SELECT g.tenant_id, count(*) FROM gone g GROUP BY g.tenant_id;
  DELETE FROM purge_guard.sessions WHERE transaction_id = pg_current_xact_id();
END
$$;
"""

# What the API and the workers call, directly or through a trigger or a policy.
RUNTIME_FUNCTIONS = (
    'purge_active(uuid)',
    'deletion_preview(text, uuid, uuid)',
    'purge_remaining(uuid)',
    'purge_rows(uuid, integer)',
    'suspend_deletion_target(uuid)',
    'deletion_request_allowed(uuid, uuid, uuid, uuid, text, uuid)',
    'claim_lifecycle_work(text, integer)',
)
# Only the owner of the schema calls these; triggers run whoever may execute them.
OWNER_FUNCTIONS = (
    'purge_audit_events(timestamptz, integer)',
    'purge_guard.targets(text)',
    'enforce_deletion_request()',
    'protect_audit_event()',
    'refuse_suspended_scope()',
    'forbid_delete()',
)

RULES = r"""
ALTER TABLE deletion_requests ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON deletion_requests
  USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());
CREATE TRIGGER deletion_requests_rules BEFORE INSERT OR UPDATE OR DELETE ON deletion_requests
  FOR EACH ROW EXECUTE FUNCTION enforce_deletion_request();

DROP TRIGGER audit_events_immutable ON audit_events;
CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION protect_audit_event();

DROP TRIGGER conflict_assessments_rules ON conflict_assessments;
CREATE TRIGGER conflict_assessments_rules BEFORE INSERT OR UPDATE ON conflict_assessments
  FOR EACH ROW EXECUTE FUNCTION enforce_conflict_assessment_rules();
CREATE TRIGGER conflict_assessments_no_delete BEFORE DELETE ON conflict_assessments
  FOR EACH ROW EXECUTE FUNCTION
  forbid_delete('conflict assessments are kept as history and never deleted');
DROP TRIGGER hypotheses_rules ON hypotheses;
CREATE TRIGGER hypotheses_rules BEFORE INSERT OR UPDATE ON hypotheses
  FOR EACH ROW EXECUTE FUNCTION enforce_hypothesis_rules();
CREATE TRIGGER hypotheses_no_delete BEFORE DELETE ON hypotheses
  FOR EACH ROW EXECUTE FUNCTION forbid_delete('hypotheses are archived, never deleted');
"""

# (table, how a row reaches its hypothesis). A row of an accepted hypothesis cannot be deleted.
HYPOTHESIS_PARTS = (
    ('hypothesis_evidence', 'hypothesis_id'),
    ('falsification_criteria', 'hypothesis_id'),
    ('experiment_proposals', 'hypothesis_id'),
    ('experiment_baselines', 'experiment_proposal_id'),
)

# (trigger, table, events, function call): checks made at commit that an accepted item keeps its
# evidence. A purge removes the item as well, so it does not queue them. The condition is
# evaluated when the row changes, not at commit, so a check another statement of the same
# transaction queued still runs.
KEEPS_EVIDENCE = (
    ('claim_evidence_keeps_acceptance', 'claim_evidence', 'UPDATE OR DELETE',
     "assert_accepted_has_evidence('claims', 'claim_evidence', 'claim_id', 'claim_id')"),
    ('research_question_evidence_keeps_acceptance', 'research_question_evidence',
     'UPDATE OR DELETE',
     "assert_accepted_has_evidence('research_questions', 'research_question_evidence', "
     "'research_question_id', 'research_question_id')"),
    ('result_evidence_keeps_acceptance', 'result_evidence', 'UPDATE OR DELETE',
     "assert_accepted_has_evidence('results', 'result_evidence', 'result_id', 'result_id')"),
    ('relationship_evidence_keeps_basis', 'relationship_evidence', 'DELETE',
     "assert_relationship_has_evidence('relationship_id')"),
    ('falsification_criteria_keeps_acceptance', 'falsification_criteria', 'UPDATE OR DELETE',
     "assert_hypothesis_has_criterion('hypothesis_id')"),
)

# Where new work enters a workspace or a project.
FENCED = (
    ('papers', 'INSERT'),
    ('paper_versions', 'INSERT'),
    ('ingestion_jobs', 'INSERT'),
    ('projects', 'INSERT'),
    ('graphrag_indexes', 'INSERT'),
    ('project_papers', 'INSERT'),
    ('research_runs', 'INSERT'),
    ('retrieval_runs', 'INSERT'),
    ('coverage_records', 'INSERT'),
    ('evidence_annotations', 'INSERT'),
    ('human_reviews', 'INSERT'),
    ('claims', 'INSERT OR UPDATE'),
    ('hypotheses', 'INSERT OR UPDATE'),
    ('conflict_assessments', 'INSERT OR UPDATE'),
    ('experiment_proposals', 'INSERT OR UPDATE'),
)


def _rights() -> None:
    """Give the runtime roles what they need, by name, and everybody else nothing."""
    for name in (*RUNTIME_FUNCTIONS, *OWNER_FUNCTIONS):
        _run(f'REVOKE ALL ON FUNCTION {name} FROM PUBLIC;')
    statements = '\n'.join(
        f"    EXECUTE format('{statement}', runtime);"
        for statement in (
            *(f'GRANT EXECUTE ON FUNCTION {name} TO %I' for name in RUNTIME_FUNCTIONS),
            'GRANT SELECT, INSERT, UPDATE ON deletion_requests, data_exports TO %I',
            # The owner's default privileges gave these.
            'REVOKE DELETE ON deletion_requests, data_exports FROM %I',
        )
    )
    _run(
        f"""
DO $$
DECLARE
  runtime text;
BEGIN
  FOR runtime IN
    SELECT DISTINCT r.rolname
    FROM pg_class c
    CROSS JOIN LATERAL aclexplode(c.relacl) a
    JOIN pg_roles r ON r.oid = a.grantee
    WHERE c.oid = 'public.outbox_events'::regclass
      AND a.privilege_type = 'INSERT'
      AND a.grantee <> c.relowner
  LOOP
{statements}
  END LOOP;
END
$$;
"""
    )


def _keeps_evidence(condition: str) -> None:
    for name, table, events, call in KEEPS_EVIDENCE:
        _run(
            f'DROP TRIGGER {name} ON {table};'
            f'CREATE CONSTRAINT TRIGGER {name} AFTER {events} ON {table} '
            f'DEFERRABLE INITIALLY DEFERRED FOR EACH ROW {condition} EXECUTE FUNCTION {call};'
        )


def _literal(value: str) -> str:
    return "'" + value.replace("'", "''") + "'"


def upgrade() -> None:
    _run(TABLES)
    for kind, table, predicate, reads in EXTRA_RULES:
        names = ', '.join(_literal(name) for name in reads)
        _run(
            'INSERT INTO purge_guard.extra_rules (kind, table_name, predicate, reads) VALUES '
            f"({_literal(kind)}, {_literal(table)}, {_literal(predicate)}, ARRAY[{names}]::text[]);"
        )
    _run(FUNCTIONS)
    _run(RULES)
    for table, column in HYPOTHESIS_PARTS:
        _run(
            f'DROP TRIGGER {table}_editable ON {table};'
            f'CREATE TRIGGER {table}_editable BEFORE INSERT OR UPDATE ON {table} '
            f"FOR EACH ROW EXECUTE FUNCTION assert_hypothesis_editable('{column}');"
            f'CREATE TRIGGER {table}_removable BEFORE DELETE ON {table} '
            'FOR EACH ROW WHEN (NOT public.purge_active(OLD.tenant_id)) '
            f"EXECUTE FUNCTION assert_hypothesis_editable('{column}');"
        )
    _keeps_evidence('WHEN (NOT public.purge_active(OLD.tenant_id))')
    for table, events in FENCED:
        _run(
            f'CREATE TRIGGER {table}_not_suspended BEFORE {events} ON {table} '
            'FOR EACH ROW EXECUTE FUNCTION refuse_suspended_scope();'
        )
    _rights()


def downgrade() -> None:
    for table, _ in FENCED:
        _run(f'DROP TRIGGER {table}_not_suspended ON {table};')
    _keeps_evidence('')
    for table, column in HYPOTHESIS_PARTS:
        _run(
            f'DROP TRIGGER {table}_removable ON {table};'
            f'DROP TRIGGER {table}_editable ON {table};'
            f'CREATE TRIGGER {table}_editable BEFORE INSERT OR UPDATE OR DELETE ON {table} '
            f"FOR EACH ROW EXECUTE FUNCTION assert_hypothesis_editable('{column}');"
        )
    _run(r"""
DROP TRIGGER hypotheses_no_delete ON hypotheses;
DROP TRIGGER hypotheses_rules ON hypotheses;
CREATE TRIGGER hypotheses_rules BEFORE INSERT OR UPDATE OR DELETE ON hypotheses
  FOR EACH ROW EXECUTE FUNCTION enforce_hypothesis_rules();
DROP TRIGGER conflict_assessments_no_delete ON conflict_assessments;
DROP TRIGGER conflict_assessments_rules ON conflict_assessments;
CREATE TRIGGER conflict_assessments_rules BEFORE INSERT OR UPDATE OR DELETE ON conflict_assessments
  FOR EACH ROW EXECUTE FUNCTION enforce_conflict_assessment_rules();
DROP TRIGGER audit_events_immutable ON audit_events;
CREATE TRIGGER audit_events_immutable BEFORE UPDATE OR DELETE ON audit_events
  FOR EACH ROW EXECUTE FUNCTION forbid_change();

CREATE OR REPLACE FUNCTION forbid_change() RETURNS trigger
LANGUAGE plpgsql
AS $$
BEGIN
  RAISE EXCEPTION 'invariant I2: % on % is not allowed, the record is immutable',
    TG_OP, TG_TABLE_NAME USING ERRCODE = 'check_violation';
END
$$;

DROP TABLE data_exports;
DROP TABLE deletion_requests;
DROP FUNCTION purge_audit_events(timestamptz, integer);
DROP FUNCTION claim_lifecycle_work(text, integer);
DROP FUNCTION refuse_suspended_scope();
DROP FUNCTION enforce_deletion_request();
DROP FUNCTION deletion_request_allowed(uuid, uuid, uuid, uuid, text, uuid);
DROP FUNCTION suspend_deletion_target(uuid);
DROP FUNCTION purge_rows(uuid, integer);
DROP FUNCTION purge_remaining(uuid);
DROP FUNCTION deletion_preview(text, uuid, uuid);
DROP FUNCTION protect_audit_event();
DROP FUNCTION forbid_delete();
DROP FUNCTION purge_active(uuid);
DROP FUNCTION purge_guard.targets(text);
DROP TABLE purge_guard.extra_rules;
DROP TABLE purge_guard.sessions;
DROP SCHEMA purge_guard;
""")
