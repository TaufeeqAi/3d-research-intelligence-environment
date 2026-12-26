"""Operator commands for deletion and retention (ADR-031, docs/architecture/data-lifecycle.md).

They are part of ``python -m app.cli``:

    delete-tenant --tenant-id ... [--confirm-name "Example Lab"]
    cancel-tenant-deletion --tenant-id ...
    list-deletions [--open]
    reapply-deletions [--ledger-file deletions.jsonl] [--dry-run]
    apply-retention [--dry-run]

``delete-tenant`` without a name only shows what would go. With the tenant's exact name it
suspends the tenant and records the request; a worker removes everything after the grace period.
``list-deletions`` prints one JSON object per line, in the form ``reapply-deletions`` reads, so
its output can be kept outside the system. ``reapply-deletions`` belongs to the recovery runbook:
run it after restoring the database or the object storage from a backup, before users come back.
``apply-retention`` is for a daily schedule.
"""

import argparse
import json
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any
from uuid import UUID

from sqlalchemy import Engine, create_engine

from app.application.lifecycle.operator import Reapplied
from app.composition import OperatorStack, chunk_index, embedder, operator_stack
from app.core.config import Settings
from app.domain.common.errors import InvalidInputError
from app.domain.lifecycle.models import DeletionRequest, LedgerEntry
from app.domain.retrieval.lexical import Bm25Encoder
from app.infrastructure.postgres.unit_of_work import PostgresUnitOfWorkFactory
from app.infrastructure.storage.ledger import parse_entry

# What a command prints (one JSON object per line) and its exit status.
type Output = tuple[list[dict[str, Any]], int]


def add_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    delete = commands.add_parser(
        "delete-tenant",
        help="delete a tenant with everything it owns, after the grace period; without "
        "--confirm-name only show what would be removed",
    )
    delete.add_argument("--tenant-id", required=True, type=UUID)
    delete.add_argument("--confirm-name", help="the tenant's name, exactly as it is shown")

    cancel = commands.add_parser(
        "cancel-tenant-deletion", help="call off a tenant's deletion during its grace period"
    )
    cancel.add_argument("--tenant-id", required=True, type=UUID)

    listing = commands.add_parser(
        "list-deletions", help="every deletion on record, one JSON object per line"
    )
    listing.add_argument(
        "--open", action="store_true", help="only those that wait or run, with their last error"
    )

    reapply = commands.add_parser(
        "reapply-deletions",
        help="after a restore: delete again what had been deleted since the backup was made",
    )
    reapply.add_argument(
        "--ledger-file", type=Path, help="entries kept outside the system (list-deletions output)"
    )
    reapply.add_argument("--dry-run", action="store_true", help="only show what would be done")

    retention = commands.add_parser(
        "apply-retention",
        help="remove expired exports, delivered outbox events and audit events past their period",
    )
    retention.add_argument("--dry-run", action="store_true", help="only count")


def _request(request: DeletionRequest) -> dict[str, Any]:
    return {
        **request.ledger_entry(request.state).as_json(),
        "step": request.step.value,
        "execute_after": request.execute_after.isoformat(),
        "counts": dict(request.counts),
        "attempts": request.attempts,
        "last_error": request.last_error,
    }


def _delete_tenant(arguments: argparse.Namespace, stack: OperatorStack) -> Output:
    preview = stack.operator.preview_tenant(arguments.tenant_id)
    shown = {
        "tenant_id": str(arguments.tenant_id),
        "name": preview.name,
        "removes": {group.value: count for group, count in preview.removed.items()},
        "total_records": preview.total_records,
    }
    if arguments.confirm_name is None:
        return [shown | {"requested": False, "next": "repeat with --confirm-name"}], 0
    request = stack.operator.delete_tenant(arguments.tenant_id, typed_name=arguments.confirm_name)
    return [shown | {"requested": True, **_request(request)}], 0


def _cancel(arguments: argparse.Namespace, stack: OperatorStack) -> Output:
    return [_request(stack.operator.cancel_tenant_deletion(arguments.tenant_id))], 0


def _list(arguments: argparse.Namespace, stack: OperatorStack) -> Output:
    requests = stack.operator.list_deletions()
    return [_request(r) for r in requests if r.state.is_active or not arguments.open], 0


def _entries(path: Path | None) -> Iterator[LedgerEntry]:
    if path is None:
        return
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as error:
        raise InvalidInputError(f"the ledger file cannot be read: {error.strerror}") from error
    for line in lines:
        if line.strip():
            yield parse_entry(line)


def _reapply(arguments: argparse.Namespace, stack: OperatorStack) -> Output:
    # Read completely first: a damaged file is reported before anything is deleted.
    extra = list(_entries(arguments.ledger_file))
    outcomes = list(stack.operator.reapply(extra, dry_run=arguments.dry_run))
    failed = any(outcome.outcome is Reapplied.FAILED for outcome in outcomes)
    summary = {
        "dry_run": arguments.dry_run,
        "checked": len(outcomes),
        **{kind.value: sum(outcome.outcome is kind for outcome in outcomes) for kind in Reapplied},
    }
    shown = [o.as_json() for o in outcomes if o.outcome is not Reapplied.NOTHING_LEFT]
    return [*shown, summary], 1 if failed else 0


def _retention(arguments: argparse.Namespace, stack: OperatorStack) -> Output:
    report = stack.retention.apply(dry_run=arguments.dry_run)
    return [report.as_json()], 1 if report.failed_export_files else 0


_COMMANDS: dict[str, Callable[[argparse.Namespace, OperatorStack], Output]] = {
    "delete-tenant": _delete_tenant,
    "cancel-tenant-deletion": _cancel,
    "list-deletions": _list,
    "reapply-deletions": _reapply,
    "apply-retention": _retention,
}
COMMANDS = frozenset(_COMMANDS)


def _stack(settings: Settings, engine: Engine) -> OperatorStack:
    index = chunk_index(settings, embedder(settings).identity, Bm25Encoder().version)
    return operator_stack(settings, PostgresUnitOfWorkFactory(engine), engine, index)


def run(arguments: argparse.Namespace, settings: Settings) -> tuple[str, int]:
    """The output of a command and its exit status. Raises DomainError when it was refused."""
    engine = create_engine(settings.effective_migration_database_url)
    try:
        lines, status = _COMMANDS[arguments.command](arguments, _stack(settings, engine))
    finally:
        engine.dispose()
    return "".join(json.dumps(line) + "\n" for line in lines), status
