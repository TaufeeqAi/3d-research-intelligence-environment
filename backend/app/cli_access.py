"""Operator commands for accounts, sessions and API tokens (ADR-035).

They are part of ``python -m app.cli``:

    disable-user --subject alice [--issuer https://login.example.org/realms/research]
    enable-user --subject alice [--issuer ...]
    end-sessions --subject alice [--issuer ...] [--revoke-api-tokens]
    revoke-all-access [--tenant-id ...] [--dry-run]

``disable-user`` closes an account at once and revokes its API tokens for good; ``enable-user``
opens it again. ``end-sessions`` signs a person out everywhere. ``revoke-all-access`` does that
for everybody and revokes every API token: it belongs to the recovery runbook, because a backup
does not know what was ended after it was made. All of them use the schema-owner connection and
print one JSON object per line.
"""

import argparse
import json
from collections.abc import Callable
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine

from app.core.config import Settings
from app.infrastructure.postgres import access_admin
from app.infrastructure.postgres.access_admin import AccountChange
from app.infrastructure.postgres.provisioning import DEV_ISSUER


def add_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    for name, text in (
        ("disable-user", "close an account at once: its sessions end, its API tokens are revoked"),
        ("enable-user", "open an account that was closed; API tokens do not come back"),
        ("end-sessions", "sign a person out everywhere"),
    ):
        command = commands.add_parser(name, help=text)
        command.add_argument("--subject", required=True, help="subject of the identity provider")
        command.add_argument("--issuer", default=DEV_ISSUER)
        if name == "end-sessions":
            command.add_argument(
                "--revoke-api-tokens",
                action="store_true",
                help="also revoke every API token of the person",
            )

    everything = commands.add_parser(
        "revoke-all-access",
        help="after a restore, or when everything may be known to others: end every session and "
        "revoke every API token",
    )
    everything.add_argument("--tenant-id", type=UUID, help="only of this tenant")
    everything.add_argument("--dry-run", action="store_true", help="only count")


def _account(change: AccountChange) -> list[dict[str, Any]]:
    return [
        {
            "tenant_id": str(change.tenant_id),
            "user_id": str(change.user_id),
            "status": change.status.value,
            "sessions_valid_from": change.sessions_valid_from.isoformat(),
            "revoked_api_tokens": change.revoked_api_tokens,
        }
    ]


def _disable(arguments: argparse.Namespace, engine: Engine) -> list[dict[str, Any]]:
    return _account(
        access_admin.disable_user(engine, issuer=arguments.issuer, subject=arguments.subject)
    )


def _enable(arguments: argparse.Namespace, engine: Engine) -> list[dict[str, Any]]:
    return _account(
        access_admin.enable_user(engine, issuer=arguments.issuer, subject=arguments.subject)
    )


def _end_sessions(arguments: argparse.Namespace, engine: Engine) -> list[dict[str, Any]]:
    return _account(
        access_admin.end_sessions(
            engine,
            issuer=arguments.issuer,
            subject=arguments.subject,
            revoke_api_tokens=arguments.revoke_api_tokens,
        )
    )


def _revoke_all(arguments: argparse.Namespace, engine: Engine) -> list[dict[str, Any]]:
    done = list(
        access_admin.revoke_all_access(
            engine, tenant_id=arguments.tenant_id, dry_run=arguments.dry_run
        )
    )
    # The last line is the summary, also for whoever runs this as a step of a recovery.
    return [
        *(
            {"tenant_id": str(d.tenant_id), "people": d.people, "api_tokens": d.api_tokens}
            for d in done
        ),
        {
            "dry_run": arguments.dry_run,
            "tenants": len(done),
            "people": sum(d.people for d in done),
            "api_tokens": sum(d.api_tokens for d in done),
        },
    ]


_COMMANDS: dict[str, Callable[[argparse.Namespace, Engine], list[dict[str, Any]]]] = {
    "disable-user": _disable,
    "enable-user": _enable,
    "end-sessions": _end_sessions,
    "revoke-all-access": _revoke_all,
}
COMMANDS = frozenset(_COMMANDS)


def run(arguments: argparse.Namespace, settings: Settings) -> str:
    """The output of a command. Raises DomainError when it was refused."""
    engine = create_engine(settings.effective_migration_database_url)
    try:
        lines = _COMMANDS[arguments.command](arguments, engine)
    finally:
        engine.dispose()
    return "".join(json.dumps(line) + "\n" for line in lines)
