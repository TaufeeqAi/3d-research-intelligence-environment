"""Least privilege for the runtime role, and no answers about other tenants (ADR-030).

The runtime role (the API and the workers) got every row privilege on every table through the
owner's default privileges, and some functions that run with the owner's rights answered
questions about rows of any tenant. Row-level security kept the rows themselves apart; this
closes what was left around it:

* **Who may exist is the operator's decision.** The runtime role can read tenants,
  organizations, users and memberships but not write them, so a flaw in the API cannot create an
  administrator or another tenant.
* **Shared registries are add-only.** The prompt, schema and model registries have no tenant and
  record which prompt produced a value; the runtime role adds entries and cannot rewrite them.
  The schema version is read-only.
* **Functions that work across tenants are granted by name.** ``resolve_principal``,
  ``claim_ingestion_job``, ``claim_outbox_events`` and ``complete_outbox_event`` were executable
  by every role of the database. Now only roles that do the work of the API and the workers may
  call them.
* **Checks do not answer for other tenants.** ``typed_ref_exists`` ran with the owner's rights
  for a tenant the caller named; it now runs with the caller's, under row-level security. The
  triggers that look up an entity, a hypothesis or a condition set only find those of the row's
  own tenant, so an identifier of another tenant gives the same error as one that does not exist.

The runtime roles are those that were granted INSERT on ``outbox_events``; the migration does
not depend on how a deployment names them. A runtime role created after this migration needs
the grants listed in docs/architecture/data-platform.md.

Revision ID: 0011
Revises: 0009
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = '0011'
down_revision: str | Sequence[str] | None = '0009'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

READ_ONLY_TABLES = ("tenants", "organizations", "users", "memberships", "alembic_version")
ADD_ONLY_TABLES = ("model_registry", "prompt_registry", "schema_registry")
CROSS_TENANT_FUNCTIONS = (
    "resolve_principal(text, text)",
    "claim_ingestion_job(text, integer)",
    "claim_outbox_events(text, integer, integer)",
    "complete_outbox_event(uuid, text, text)",
)
# Trigger functions run whoever may execute them; nobody needs to call them directly.
TRIGGER_FUNCTIONS = (
    "assert_accepted_has_evidence()",
    "assert_entity_type()",
    "assert_hypothesis_has_criterion()",
    "assert_relationship_has_evidence()",
    "assert_version_has_primary_asset()",
)
TYPED_REF = "typed_ref_exists(uuid, uuid, text, uuid)"


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


def _for_runtime_roles(*statements: str) -> None:
    """Run each statement once per runtime role, with %I standing for its name."""
    body = "\n".join(f"    EXECUTE format('{statement}', runtime);" for statement in statements)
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
{body}
  END LOOP;
END
$$;
"""
    )


def _lookup_functions(*, scoped: bool) -> str:
    """The trigger functions that look up another record, with or without the tenant."""
    entity = "AND e.tenant_id = NEW.tenant_id" if scoped else ""
    proposal = "AND p.tenant_id = (item ->> 'tenant_id')::uuid" if scoped else ""
    hypothesis = "AND h.tenant_id = (item ->> 'tenant_id')::uuid" if scoped else ""
    condition_set = "AND s.tenant_id = NEW.tenant_id" if scoped else ""
    return f"""
CREATE OR REPLACE FUNCTION assert_entity_type() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  entity_id uuid := (to_jsonb(NEW) ->> TG_ARGV[0])::uuid;
BEGIN
  IF entity_id IS NOT NULL AND NOT EXISTS (
    SELECT 1 FROM entities e WHERE e.id = entity_id AND e.entity_type = TG_ARGV[1] {entity})
  THEN
    RAISE EXCEPTION '%.% must reference an entity of type %',
      TG_TABLE_NAME, TG_ARGV[0], TG_ARGV[1] USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION assert_hypothesis_editable() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
DECLARE
  rows jsonb[];
  item jsonb;
  hypothesis uuid;
  current_status text;
BEGIN
  IF TG_OP = 'INSERT' THEN
    rows := ARRAY[to_jsonb(NEW)];
  ELSIF TG_OP = 'DELETE' THEN
    rows := ARRAY[to_jsonb(OLD)];
  ELSE
    rows := ARRAY[to_jsonb(OLD), to_jsonb(NEW)];
  END IF;
  FOREACH item IN ARRAY rows LOOP
    IF TG_ARGV[0] = 'experiment_proposal_id' THEN
      SELECT p.hypothesis_id INTO hypothesis FROM experiment_proposals p
      WHERE p.id = (item ->> 'experiment_proposal_id')::uuid {proposal};
    ELSE
      hypothesis := (item ->> 'hypothesis_id')::uuid;
    END IF;
    SELECT h.status INTO current_status FROM hypotheses h
    WHERE h.id = hypothesis {hypothesis};
    IF current_status IS NOT NULL AND current_status NOT IN ('draft', 'proposed') THEN
      RAISE EXCEPTION 'hypothesis % is %; its % cannot change', hypothesis, current_status,
        TG_TABLE_NAME USING ERRCODE = 'check_violation';
    END IF;
  END LOOP;
  IF TG_OP = 'DELETE' THEN
    RETURN OLD;
  END IF;
  RETURN NEW;
END
$$;

CREATE OR REPLACE FUNCTION assert_planned_condition() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path = public, pg_temp
AS $$
BEGIN
  IF NEW.value_source = 'planned' AND NOT EXISTS (
    SELECT 1 FROM condition_sets s
    WHERE s.id = NEW.condition_set_id AND s.project_id IS NOT NULL {condition_set})
  THEN
    RAISE EXCEPTION 'a planned condition must belong to a project''s condition set'
      USING ERRCODE = 'check_violation';
  END IF;
  RETURN NEW;
END
$$;
"""


def upgrade() -> None:
    _for_runtime_roles(
        *(f"REVOKE INSERT, UPDATE, DELETE ON {table} FROM %I" for table in READ_ONLY_TABLES),
        *(f"REVOKE UPDATE, DELETE ON {table} FROM %I" for table in ADD_ONLY_TABLES),
        *(f"GRANT EXECUTE ON FUNCTION {name} TO %I" for name in CROSS_TENANT_FUNCTIONS),
    )
    for name in (*CROSS_TENANT_FUNCTIONS, *TRIGGER_FUNCTIONS):
        _run(f"REVOKE ALL ON FUNCTION {name} FROM PUBLIC;")
    _run(f"ALTER FUNCTION {TYPED_REF} SECURITY INVOKER;")
    _run(_lookup_functions(scoped=True))


def downgrade() -> None:
    _run(_lookup_functions(scoped=False))
    _run(f"ALTER FUNCTION {TYPED_REF} SECURITY DEFINER;")
    for name in (*CROSS_TENANT_FUNCTIONS, *TRIGGER_FUNCTIONS):
        _run(f"GRANT EXECUTE ON FUNCTION {name} TO PUBLIC;")
    _for_runtime_roles(
        *(f"REVOKE EXECUTE ON FUNCTION {name} FROM %I" for name in CROSS_TENANT_FUNCTIONS),
        *(f"GRANT UPDATE, DELETE ON {table} TO %I" for table in ADD_ONLY_TABLES),
        *(f"GRANT INSERT, UPDATE, DELETE ON {table} TO %I" for table in READ_ONLY_TABLES),
    )
