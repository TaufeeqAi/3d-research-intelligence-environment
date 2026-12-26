"""Give up on outbox events that can never be delivered; renew and release worker leases.

Until now a failed delivery was repeated for ever. An event that no attempt can deliver (a defect
in a handler, a record that breaks a rule) held back every later event of its aggregate and kept
its ingestion job in INDEXING without end. From here on:

* ``outbox_events.failed_at`` marks an event that was given up. It is no longer handed out and no
  longer holds back the events after it. It can be queued again.
* ``fail_outbox_event`` records a failed delivery. A failure of a dependency (the search index is
  down) is repeated every 30 seconds and never counts, so an outage of any length ends by itself;
  any other failure counts, backs off, and is given up after a number of attempts.
* ``release_worker_leases`` frees what a worker still holds, so that work interrupted by a stop, a
  crash or a lost database connection is picked up at once instead of when its lease expires.
* ``extend_job_lease`` lets a worker renew the lease of the job it is working on. A stage that
  waits long for a slow model provider keeps its job, and leases can be short enough for a dead
  worker's job to be taken over within minutes. Renewing a lease changes nothing about the job, so
  it no longer raises ``row_version``, which the worker's own next save is checked against.

The new functions run with the owner's rights and work across tenants, so only the runtime roles may
call them: those that were granted INSERT on ``outbox_events``, whatever a deployment names them.

``complete_outbox_event`` keeps its signature and behaviour: a worker of the previous version may
run beside this one while a deployment rolls over.

Revision ID: 0012
Revises: 0011
Create Date: 2026-12-24
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = '0012'
down_revision: str | Sequence[str] | None = '0011'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READY = (
    "'UPLOADED', 'VALIDATING', 'PARSING', 'EXTRACTING', 'VERIFYING', 'PERSISTING', 'INDEXING', "
    "'RETRY_PENDING'"
)


def _claim(skip_given_up: bool) -> str:
    own = "AND e.failed_at IS NULL" if skip_given_up else ""
    earlier = "AND earlier.failed_at IS NULL" if skip_given_up else ""
    return f"""
CREATE OR REPLACE FUNCTION claim_outbox_events(
  p_worker text, p_limit integer, p_lease_seconds integer)
RETURNS SETOF outbox_events
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  WITH candidates AS (
    SELECT e.id
    FROM outbox_events e
    WHERE e.processed_at IS NULL {own}
      AND (e.available_at IS NULL OR e.available_at <= now())
      AND (e.lease_expires_at IS NULL OR e.lease_expires_at < now())
      AND NOT EXISTS (
        SELECT 1 FROM outbox_events earlier
        WHERE earlier.tenant_id = e.tenant_id
          AND earlier.aggregate_id = e.aggregate_id
          AND earlier.processed_at IS NULL {earlier}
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
"""


FUNCTIONS = f"""
-- Records a failed delivery by the worker that holds the lease. Returns whether the event was
-- given up. A transient failure (p_transient: a dependency is down) does not count.
CREATE FUNCTION fail_outbox_event(
  p_id uuid, p_worker text, p_error text, p_transient boolean, p_max_attempts integer)
RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  given_up boolean;
BEGIN
  UPDATE outbox_events
  SET attempts = attempts + CASE WHEN p_transient THEN 0 ELSE 1 END,
      last_error = left(p_error, 2000),
      lease_owner = NULL,
      lease_expires_at = NULL,
      failed_at = CASE WHEN NOT p_transient AND attempts + 1 >= p_max_attempts THEN now() END,
      available_at = now() + CASE
        WHEN p_transient THEN interval '30 seconds'
        ELSE make_interval(secs => least(30 * power(2, attempts), 3600)) END
  WHERE id = p_id AND lease_owner = p_worker AND processed_at IS NULL
  RETURNING failed_at IS NOT NULL INTO given_up;
  RETURN coalesce(given_up, false);
END
$$;

-- Frees every job and event the worker still holds; returns how many. A worker calls it for
-- itself: when it starts (a container that was killed comes back under the same name), after it
-- lost the database, and when it stops. Only in the first case was it interrupted, and only then
-- does a job keep the mark of the stage it was in, by which the next worker counts an attempt:
-- the file may be what killed the worker. An outage of the database counts for nothing.
CREATE FUNCTION release_worker_leases(p_worker text, p_interrupted boolean) RETURNS integer
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  jobs integer;
  events integer;
BEGIN
  UPDATE ingestion_jobs SET lease_owner = NULL, lease_expires_at = NULL,
    stage_outputs = CASE WHEN p_interrupted THEN stage_outputs
                         ELSE stage_outputs - 'in_progress' END
  WHERE lease_owner = p_worker AND state IN ({READY});
  GET DIAGNOSTICS jobs = ROW_COUNT;
  UPDATE outbox_events SET lease_owner = NULL, lease_expires_at = NULL
  WHERE lease_owner = p_worker AND processed_at IS NULL;
  GET DIAGNOSTICS events = ROW_COUNT;
  RETURN jobs + events;
END
$$;

-- Renews the lease of a job the worker holds. Returns false when it no longer does.
CREATE FUNCTION extend_job_lease(p_job uuid, p_worker text, p_lease_seconds integer)
RETURNS boolean
LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  UPDATE ingestion_jobs SET lease_expires_at = now() + make_interval(secs => p_lease_seconds)
  WHERE id = p_job AND lease_owner = p_worker AND state IN ({READY});
  RETURN FOUND;
END
$$;
"""

TOUCH = (
    "CREATE TRIGGER ingestion_jobs_touch BEFORE UPDATE ON ingestion_jobs "
    "FOR EACH ROW {when}EXECUTE FUNCTION touch_row();"
)
CHANGED = (
    "WHEN ((to_jsonb(OLD) - 'lease_expires_at') "
    "IS DISTINCT FROM (to_jsonb(NEW) - 'lease_expires_at')) "
)

FUNCTION_SIGNATURES = (
    "extend_job_lease(uuid, text, integer)",
    "release_worker_leases(text, boolean)",
    "fail_outbox_event(uuid, text, text, boolean, integer)",
)


GRANTS = """
DO $$
DECLARE
  signature text;
  runtime text;
BEGIN
  FOREACH signature IN ARRAY ARRAY[{signatures}] LOOP
    EXECUTE format('REVOKE ALL ON FUNCTION %s FROM PUBLIC', signature);
    FOR runtime IN
      SELECT DISTINCT r.rolname
      FROM pg_class c
      CROSS JOIN LATERAL aclexplode(c.relacl) a
      JOIN pg_roles r ON r.oid = a.grantee
      WHERE c.oid = 'public.outbox_events'::regclass
        AND a.privilege_type = 'INSERT'
        AND a.grantee <> c.relowner
    LOOP
      EXECUTE format('GRANT EXECUTE ON FUNCTION %s TO %I', signature, runtime);
    END LOOP;
  END LOOP;
END
$$;
""".format(signatures=", ".join(f"'{signature}'" for signature in FUNCTION_SIGNATURES))


def _run(sql: str) -> None:
    """Execute SQL exactly as written (PL/pgSQL bodies contain % and several statements)."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def upgrade() -> None:
    op.add_column(
        'outbox_events', sa.Column('failed_at', sa.DateTime(timezone=True), nullable=True)
    )
    op.create_check_constraint(
        op.f('ck_outbox_events_failed_not_processed'), 'outbox_events',
        'failed_at IS NULL OR processed_at IS NULL',
    )
    op.create_index(
        'ix_outbox_events_failed', 'outbox_events', ['failed_at'], unique=False,
        postgresql_where=sa.text('failed_at IS NOT NULL'),
    )
    _run(_claim(skip_given_up=True))
    _run(FUNCTIONS)
    _run(GRANTS)
    _run("DROP TRIGGER ingestion_jobs_touch ON ingestion_jobs;" + TOUCH.format(when=CHANGED))


def downgrade() -> None:
    _run("DROP TRIGGER ingestion_jobs_touch ON ingestion_jobs;" + TOUCH.format(when=""))
    for signature in FUNCTION_SIGNATURES:
        _run(f"DROP FUNCTION IF EXISTS {signature};")
    _run(_claim(skip_given_up=False))
    op.drop_index(
        'ix_outbox_events_failed', table_name='outbox_events',
        postgresql_where=sa.text('failed_at IS NOT NULL'),
    )
    op.drop_constraint(
        op.f('ck_outbox_events_failed_not_processed'), 'outbox_events', type_='check'
    )
    op.drop_column('outbox_events', 'failed_at')
