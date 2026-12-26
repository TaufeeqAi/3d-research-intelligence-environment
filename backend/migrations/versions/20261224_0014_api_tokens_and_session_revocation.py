"""API tokens for programs, and ending a person's sessions on the server (ADR-035).

* ``api_tokens`` holds one row per token: whose it is, what it narrows that person's rights to,
  and the SHA-256 of its text. The text itself is stored nowhere. What a token may do, and for
  whom, cannot be changed after it was made; a revoked token cannot come back; and the runtime
  role cannot delete one. ``api_token_settings`` lets an organization turn tokens off.
* ``resolve_api_token`` finds a token before any tenant is known, like ``resolve_principal`` does
  for a signed-in person. It answers for one lookup id at a time and says why a token is no
  longer accepted, so the state of the token, its person, their role, the tenant, the
  organization's setting and the workspace are all read again on every request.
* ``users.sessions_valid_from`` is the time before which nothing a person signed in with counts
  any more. ``resolve_principal`` returns it with the person, so the check costs no further
  query. The runtime role may not write users (revision 0011); ``end_user_sessions`` lets it move
  this one time forward to now, for a person of the current tenant, and nothing else.
* ``audit_events.api_token_id`` tells what a person did from what a program did for them. No
  foreign key: the trail outlives the token.

The functions are granted by name to the runtime roles, which are those that were granted INSERT
on ``outbox_events``, whatever a deployment names them (ADR-030).

Going back drops every token. ``resolve_principal`` loses its fifth column, so the previous
version of the backend, which names the columns it reads, runs on either revision.

Revision ID: 0014
Revises: 0013
Create Date: 2026-12-24
"""

from collections.abc import Sequence

from alembic import op

revision: str = "0014"
down_revision: str | Sequence[str] | None = "0013"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _run(sql: str) -> None:
    """Execute SQL exactly as written."""
    op.get_bind().execution_options(no_parameters=True).exec_driver_sql(sql)


TABLES = r"""
CREATE TABLE api_tokens (
  id uuid DEFAULT uuidv7() NOT NULL,
  tenant_id uuid NOT NULL,
  user_id uuid NOT NULL,
  organization_id uuid NOT NULL,
  workspace_id uuid,
  name text NOT NULL,
  lookup_id text NOT NULL,
  secret_hash text NOT NULL,
  previous_secret_hash text,
  previous_valid_until timestamptz,
  scopes text[] NOT NULL,
  secret_created_at timestamptz NOT NULL,
  expires_at timestamptz NOT NULL,
  last_used_at timestamptz,
  last_refused_at timestamptz,
  revoked_at timestamptz,
  revoked_by uuid,
  created_at timestamptz DEFAULT now() NOT NULL,
  created_by uuid,
  CONSTRAINT pk_api_tokens PRIMARY KEY (id),
  CONSTRAINT ck_api_tokens_name_length CHECK (char_length(name) BETWEEN 1 AND 80),
  CONSTRAINT ck_api_tokens_lookup_id_format CHECK (lookup_id ~ '^[0-9A-Za-z]{16}$'),
  CONSTRAINT ck_api_tokens_secret_hash_is_sha256 CHECK (secret_hash ~ '^[0-9a-f]{64}$'),
  CONSTRAINT ck_api_tokens_previous_secret_hash_is_sha256
    CHECK (previous_secret_hash ~ '^[0-9a-f]{64}$'),
  CONSTRAINT ck_api_tokens_previous_complete
    CHECK ((previous_secret_hash IS NULL) = (previous_valid_until IS NULL)),
  CONSTRAINT ck_api_tokens_scopes_allowed CHECK (
    cardinality(scopes) > 0
    AND scopes <@ ARRAY['manage_projects', 'read', 'write_claims', 'write_library']),
  CONSTRAINT ck_api_tokens_lifetime_bounded CHECK (
    expires_at > secret_created_at
    AND expires_at <= secret_created_at + interval '366 days'),
  CONSTRAINT ck_api_tokens_revoked_by_needs_time
    CHECK (revoked_by IS NULL OR revoked_at IS NOT NULL),
  CONSTRAINT fk_api_tokens_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id),
  CONSTRAINT fk_api_tokens_user_id
    FOREIGN KEY (tenant_id, user_id) REFERENCES users (tenant_id, id),
  CONSTRAINT fk_api_tokens_organization_id
    FOREIGN KEY (tenant_id, organization_id) REFERENCES organizations (tenant_id, id),
  CONSTRAINT fk_api_tokens_workspace_id
    FOREIGN KEY (tenant_id, workspace_id) REFERENCES workspaces (tenant_id, id),
  CONSTRAINT fk_api_tokens_revoked_by
    FOREIGN KEY (tenant_id, revoked_by) REFERENCES users (tenant_id, id),
  CONSTRAINT fk_api_tokens_created_by
    FOREIGN KEY (tenant_id, created_by) REFERENCES users (tenant_id, id),
  CONSTRAINT uq_api_tokens_lookup_id UNIQUE (lookup_id),
  CONSTRAINT uq_api_tokens_scope UNIQUE (tenant_id, id)
);
CREATE INDEX ix_api_tokens_user_id ON api_tokens (user_id);
CREATE INDEX ix_api_tokens_organization_id ON api_tokens (organization_id);
CREATE INDEX ix_api_tokens_workspace_id ON api_tokens (workspace_id);
CREATE INDEX ix_api_tokens_revoked_by ON api_tokens (revoked_by);

-- What a token is for never changes: a wider one is a new token, with a new secret.
CREATE TRIGGER api_tokens_fixed BEFORE UPDATE ON api_tokens
  FOR EACH ROW EXECUTE FUNCTION forbid_column_change(
    'id', 'tenant_id', 'user_id', 'organization_id', 'workspace_id', 'name', 'lookup_id', 'scopes',
    'created_at', 'created_by');
-- A revoked token stays revoked. When it was last refused may still be noted.
CREATE TRIGGER api_tokens_revocation_is_final BEFORE UPDATE ON api_tokens
  FOR EACH ROW WHEN (
    OLD.revoked_at IS NOT NULL AND (
      NEW.revoked_at IS DISTINCT FROM OLD.revoked_at
      OR NEW.revoked_by IS DISTINCT FROM OLD.revoked_by
      OR NEW.secret_hash IS DISTINCT FROM OLD.secret_hash
      OR NEW.previous_secret_hash IS DISTINCT FROM OLD.previous_secret_hash
      OR NEW.previous_valid_until IS DISTINCT FROM OLD.previous_valid_until
      OR NEW.expires_at IS DISTINCT FROM OLD.expires_at))
  EXECUTE FUNCTION forbid_change();

CREATE TABLE api_token_settings (
  id uuid DEFAULT uuidv7() NOT NULL,
  tenant_id uuid NOT NULL,
  organization_id uuid NOT NULL,
  tokens_enabled boolean NOT NULL,
  created_at timestamptz DEFAULT now() NOT NULL,
  created_by uuid,
  updated_at timestamptz DEFAULT now() NOT NULL,
  row_version integer DEFAULT 1 NOT NULL,
  CONSTRAINT pk_api_token_settings PRIMARY KEY (id),
  CONSTRAINT fk_api_token_settings_tenant_id FOREIGN KEY (tenant_id) REFERENCES tenants (id),
  CONSTRAINT fk_api_token_settings_organization_id
    FOREIGN KEY (tenant_id, organization_id) REFERENCES organizations (tenant_id, id),
  CONSTRAINT fk_api_token_settings_created_by
    FOREIGN KEY (tenant_id, created_by) REFERENCES users (tenant_id, id),
  CONSTRAINT uq_api_token_settings_organization UNIQUE (tenant_id, organization_id),
  CONSTRAINT uq_api_token_settings_scope UNIQUE (tenant_id, id)
);
CREATE INDEX ix_api_token_settings_organization_id ON api_token_settings (organization_id);
CREATE TRIGGER api_token_settings_touch BEFORE UPDATE ON api_token_settings
  FOR EACH ROW EXECUTE FUNCTION touch_row();

ALTER TABLE api_tokens ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON api_tokens
  USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());
ALTER TABLE api_token_settings ENABLE ROW LEVEL SECURITY;
CREATE POLICY tenant_isolation ON api_token_settings
  USING (tenant_id = app_current_tenant()) WITH CHECK (tenant_id = app_current_tenant());

ALTER TABLE users ADD COLUMN sessions_valid_from timestamptz;
ALTER TABLE audit_events ADD COLUMN api_token_id uuid;
ALTER TABLE audit_events ADD CONSTRAINT ck_audit_events_token_acts_for_a_person
  CHECK (api_token_id IS NULL OR actor_kind = 'user');
"""

# The return type of a function cannot be changed, so it is made again.
RESOLVE_PRINCIPAL = r"""
DROP FUNCTION resolve_principal(text, text);
CREATE FUNCTION resolve_principal(p_issuer text, p_subject text)
RETURNS TABLE (
  user_id uuid, tenant_id uuid, user_status text, tenant_status text,
  sessions_valid_from timestamptz)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT u.id, u.tenant_id, u.status, t.status, u.sessions_valid_from
  FROM users u JOIN tenants t ON t.id = u.tenant_id
  WHERE u.issuer = p_issuer AND u.external_subject = p_subject
$$;
"""

PREVIOUS_RESOLVE_PRINCIPAL = r"""
DROP FUNCTION resolve_principal(text, text);
CREATE FUNCTION resolve_principal(p_issuer text, p_subject text)
RETURNS TABLE (user_id uuid, tenant_id uuid, user_status text, tenant_status text)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT u.id, u.tenant_id, u.status, t.status
  FROM users u JOIN tenants t ON t.id = u.tenant_id
  WHERE u.issuer = p_issuer AND u.external_subject = p_subject
$$;
"""

FUNCTIONS = r"""
-- Finds the token with this lookup id in any tenant, for the backend to compare its secret with
-- the one presented. "refusal" says why the token is not accepted although its secret is right;
-- the backend tells nobody before the secret matched. The hashes are of random values of more
-- than 256 bits, so they do not help anyone who reads them.
CREATE FUNCTION resolve_api_token(p_lookup_id text)
RETURNS TABLE (
  token_id uuid, tenant_id uuid, user_id uuid, display_name text, organization_id uuid,
  role text, workspace_id uuid, scopes text[], secret_hash text, previous_secret_hash text,
  previous_valid boolean, refusal text, use_is_noted boolean)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  SELECT k.id, k.tenant_id, k.user_id, u.display_name, k.organization_id,
    m.role, k.workspace_id, k.scopes, k.secret_hash, k.previous_secret_hash,
    coalesce(k.previous_valid_until > now(), false),
    CASE
      WHEN k.revoked_at IS NOT NULL THEN 'revoked'
      WHEN k.expires_at <= now() THEN 'expired'
      WHEN u.status <> 'active' OR t.status <> 'active' THEN 'inactive'
      WHEN m.role IS NULL THEN 'no_role'
      WHEN NOT coalesce(s.tokens_enabled, true) THEN 'turned_off'
      WHEN k.workspace_id IS NOT NULL
        AND (w.status <> 'active' OR w.organization_id <> k.organization_id)
        THEN 'workspace_closed'
    END,
    coalesce(k.last_used_at > now() - interval '1 minute', false)
  FROM api_tokens k
  JOIN tenants t ON t.id = k.tenant_id
  JOIN users u ON u.tenant_id = k.tenant_id AND u.id = k.user_id
  LEFT JOIN memberships m ON m.tenant_id = k.tenant_id AND m.user_id = k.user_id
    AND m.organization_id = k.organization_id
  LEFT JOIN api_token_settings s ON s.tenant_id = k.tenant_id
    AND s.organization_id = k.organization_id
  LEFT JOIN workspaces w ON w.tenant_id = k.tenant_id AND w.id = k.workspace_id
  WHERE k.lookup_id = p_lookup_id
$$;

-- Ends the sessions a person of the current tenant has now. It can only take access away: the
-- time never moves back and cannot be chosen. NULL when there is no such person here.
CREATE FUNCTION end_user_sessions(p_user_id uuid) RETURNS timestamptz
LANGUAGE sql VOLATILE SECURITY DEFINER SET search_path = public, pg_temp
AS $$
  UPDATE users
  SET sessions_valid_from = greatest(sessions_valid_from, clock_timestamp())
  WHERE id = p_user_id AND tenant_id = app_current_tenant()
  RETURNING sessions_valid_from
$$;
"""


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


def _grant(*functions: str) -> None:
    for name in functions:
        _run(f"REVOKE ALL ON FUNCTION {name} FROM PUBLIC;")
    _for_runtime_roles(*(f"GRANT EXECUTE ON FUNCTION {name} TO %I" for name in functions))


def upgrade() -> None:
    _run(TABLES)
    _run(RESOLVE_PRINCIPAL)
    _run(FUNCTIONS)
    _grant("resolve_principal(text, text)", "resolve_api_token(text)", "end_user_sessions(uuid)")
    _for_runtime_roles(
        "GRANT SELECT, INSERT, UPDATE ON api_tokens, api_token_settings TO %I",
        # The owner's default privileges gave these.
        "REVOKE DELETE ON api_tokens, api_token_settings FROM %I",
    )


def downgrade() -> None:
    _run(
        "DROP FUNCTION end_user_sessions(uuid);"
        "DROP FUNCTION resolve_api_token(text);"
        "ALTER TABLE audit_events DROP CONSTRAINT ck_audit_events_token_acts_for_a_person;"
        "ALTER TABLE audit_events DROP COLUMN api_token_id;"
        "DROP TABLE api_token_settings;"
        "DROP TABLE api_tokens;"
    )
    _run(PREVIOUS_RESOLVE_PRINCIPAL)
    _run("ALTER TABLE users DROP COLUMN sessions_valid_from;")
    _grant("resolve_principal(text, text)")
