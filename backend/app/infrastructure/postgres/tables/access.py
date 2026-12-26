"""API tokens and the setting that turns them off (ADR-035)."""

from sqlalchemy import Boolean, CheckConstraint, Column, Text
from sqlalchemy.dialects.postgresql import ARRAY

from app.domain.identity.policy import TOKEN_PERMISSIONS
from app.domain.identity.tokens import LOOKUP_LENGTH, MAX_NAME_LENGTH
from app.infrastructure.postgres.schema import (
    Scope,
    define,
    ref,
    sha256_column,
    timestamp,
    uq,
    user_ref,
)

_ALLOWED = ", ".join(f"'{permission.value}'" for permission in sorted(TOKEN_PERMISSIONS))

api_tokens = define(
    "api_tokens",
    Scope.TENANT,
    user_ref("user_id"),
    ref("organization_id", "organizations", Scope.TENANT),
    # Every workspace of the organization the person may enter, or only this one.
    ref("workspace_id", "workspaces", Scope.TENANT, nullable=True),
    Column("name", Text, nullable=False),
    # The part of the token that is not secret and finds this row.
    Column("lookup_id", Text, nullable=False),
    # SHA-256 of the whole token. The token itself is shown once and stored nowhere.
    sha256_column("secret_hash"),
    # The secret before the last rotation, and until when it still works.
    sha256_column("previous_secret_hash", nullable=True),
    timestamp("previous_valid_until"),
    # What the token narrows its person's role to. The role itself is read on every request.
    Column("scopes", ARRAY(Text), nullable=False),
    timestamp("secret_created_at", nullable=False),
    timestamp("expires_at", nullable=False),
    # Written about once a minute while the token is used.
    timestamp("last_used_at"),
    # The last time a refusal went to the audit trail, which it does once an hour at most.
    timestamp("last_refused_at"),
    timestamp("revoked_at"),
    user_ref("revoked_by", nullable=True),
    CheckConstraint(f"char_length(name) BETWEEN 1 AND {MAX_NAME_LENGTH}", name="name_length"),
    CheckConstraint(f"lookup_id ~ '^[0-9A-Za-z]{{{LOOKUP_LENGTH}}}$'", name="lookup_id_format"),
    CheckConstraint(
        "(previous_secret_hash IS NULL) = (previous_valid_until IS NULL)", name="previous_complete"
    ),
    # Widening what tokens may do takes a migration as well as a change of the policy.
    CheckConstraint(
        f"cardinality(scopes) > 0 AND scopes <@ ARRAY[{_ALLOWED}]", name="scopes_allowed"
    ),
    CheckConstraint(
        "expires_at > secret_created_at AND expires_at <= secret_created_at + interval '366 days'",
        name="lifetime_bounded",
    ),
    CheckConstraint("revoked_by IS NULL OR revoked_at IS NOT NULL", name="revoked_by_needs_time"),
    uq("lookup_id"),
)

api_token_settings = define(
    "api_token_settings",
    Scope.TENANT,
    ref("organization_id", "organizations", Scope.TENANT),
    # An organization without a row allows tokens.
    Column("tokens_enabled", Boolean, nullable=False),
    uq("tenant_id", "organization_id", key="organization"),
    mutable=True,
)
