"""Totals of the work queues for metrics (ADR-033).

The application role sees one tenant at a time, so the backlog and the age of the oldest work,
which the alert rules need for the whole deployment, come from a SECURITY DEFINER function like
the ones that hand out work (revision 0003). ``work_queue_statistics`` returns totals by job state
and by event type. Both are names from the code; no identifier, tenant or payload is returned.
Events that were given up (revision 0012) are a queue of their own: nothing delivers them any more
unless an operator queues them again, so they must neither age the backlog nor be forgotten.
Like those functions, only the runtime roles may call it (ADR-030): the roles that were granted
INSERT on ``outbox_events``, whatever a deployment names them.

No table changes.

Revision ID: 0013
Revises: 0012
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = '0013'
down_revision: str | Sequence[str] | None = '0012'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FUNCTION = r"""
CREATE FUNCTION work_queue_statistics()
RETURNS TABLE (
  queue text, label text, waiting bigint, failing bigint, oldest_seconds double precision)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT 'ingestion_jobs', j.state, count(*),
    count(*) FILTER (WHERE j.attempt_count > 0),
    -- Only jobs a worker could take now: not leased, not in a back-off, not with a reviewer.
    extract(epoch FROM now() - min(j.available_at) FILTER (
      WHERE j.state <> 'NEEDS_REVIEW'
        AND j.available_at <= now()
        AND (j.lease_expires_at IS NULL OR j.lease_expires_at < now())))::double precision
  FROM ingestion_jobs j
  WHERE j.state NOT IN ('COMPLETED', 'FAILED', 'CANCELLED')
  GROUP BY j.state
  UNION ALL
  SELECT 'outbox_events', e.event_type, count(*),
    -- A failure that only waits for a dependency is not counted as an attempt.
    count(*) FILTER (WHERE e.attempts > 0 OR e.last_error IS NOT NULL),
    extract(epoch FROM now() - min(e.created_at))::double precision
  FROM outbox_events e
  WHERE e.processed_at IS NULL AND e.failed_at IS NULL
  GROUP BY e.event_type
  UNION ALL
  SELECT 'outbox_events_given_up', e.event_type, count(*), count(*),
    extract(epoch FROM now() - min(e.created_at))::double precision
  FROM outbox_events e
  WHERE e.failed_at IS NOT NULL
  GROUP BY e.event_type
$$;
"""

GRANTS = r"""
REVOKE ALL ON FUNCTION work_queue_statistics() FROM PUBLIC;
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
    EXECUTE format('GRANT EXECUTE ON FUNCTION work_queue_statistics() TO %I', runtime);
  END LOOP;
END
$$;
"""


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    _run(FUNCTION)
    _run(GRANTS)


def downgrade() -> None:
    _run("DROP FUNCTION IF EXISTS work_queue_statistics();")
