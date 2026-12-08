"""Operator commands.

    uv run python -m app.cli create-tenant --name "Example Lab" --slug example-lab \
        --admin-subject alice --admin-name "Alice Example"
    uv run python -m app.cli add-user --tenant-id ... --organization-id ... \
        --subject bob --name "Bob Example" --role reviewer

Both commands use the schema-owner connection (RESEARCH_MIGRATION_DATABASE_URL), because the
application role is not allowed to create tenants.
"""

import argparse
import json
import sys
from collections.abc import Sequence
from uuid import UUID

from sqlalchemy import create_engine

from app.core.config import get_settings
from app.domain.common.errors import DomainError
from app.domain.vocabulary import Role
from app.infrastructure.postgres.provisioning import DEV_ISSUER, add_user, provision_tenant


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python -m app.cli", description=__doc__.splitlines()[0])
    commands = parser.add_subparsers(dest="command", required=True)

    tenant = commands.add_parser("create-tenant", help="create a tenant and its administrator")
    tenant.add_argument("--name", required=True)
    tenant.add_argument("--slug", required=True, help="lowercase letters, digits and hyphens")
    tenant.add_argument("--organization", help="organization name (defaults to the tenant name)")
    tenant.add_argument("--admin-subject", required=True, help="subject of the identity provider")
    tenant.add_argument("--admin-name", required=True)
    tenant.add_argument("--admin-email")
    tenant.add_argument("--issuer", default=DEV_ISSUER)

    user = commands.add_parser("add-user", help="register a user in an organization")
    user.add_argument("--tenant-id", required=True, type=UUID)
    user.add_argument("--organization-id", required=True, type=UUID)
    user.add_argument("--subject", required=True)
    user.add_argument("--name", required=True)
    user.add_argument("--email")
    user.add_argument("--role", required=True, choices=[role.value for role in Role])
    user.add_argument("--issuer", default=DEV_ISSUER)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    arguments = _parser().parse_args(argv)
    engine = create_engine(get_settings().effective_migration_database_url)
    try:
        if arguments.command == "create-tenant":
            created = provision_tenant(
                engine,
                name=arguments.name,
                slug=arguments.slug,
                organization_name=arguments.organization or arguments.name,
                admin_subject=arguments.admin_subject,
                admin_display_name=arguments.admin_name,
                admin_email=arguments.admin_email,
                admin_issuer=arguments.issuer,
            )
            result = {
                "tenant_id": str(created.tenant_id),
                "organization_id": str(created.organization_id),
                "admin_user_id": str(created.admin_user_id),
            }
        else:
            user_id = add_user(
                engine,
                tenant_id=arguments.tenant_id,
                organization_id=arguments.organization_id,
                subject=arguments.subject,
                display_name=arguments.name,
                role=Role(arguments.role),
                email=arguments.email,
                issuer=arguments.issuer,
            )
            result = {"user_id": str(user_id)}
    except DomainError as error:
        sys.stderr.write(f"error: {error.detail}\n")
        return 1
    finally:
        engine.dispose()
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
