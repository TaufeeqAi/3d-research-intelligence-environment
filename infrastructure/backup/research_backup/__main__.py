"""The backup tool.

    python -m research_backup create                 make a set, then remove the expired ones
    python -m research_backup list                   the sets, and which are verified
    python -m research_backup check SET              read a whole set and compare every checksum
    python -m research_backup prune [--dry-run]      remove what the retention rule does not keep
    python -m research_backup restore SET            restore into an empty installation
    python -m research_backup verify                 check a running installation

SET is the name of a set, or ``latest`` for the newest complete one. Results are JSON on standard
output, progress is on standard error. Exit status: 0 done, 1 failed, 2 refused without changing
anything, 3 finished with something missing or not verified.
"""

import argparse
import json
import os
import sys
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from research_backup import installation
from research_backup.config import BackupSettings
from research_backup.create import create, prune, raise_for_problems
from research_backup.crypto import Age
from research_backup.errors import BackupError, IncompleteError, RefusedError
from research_backup.objects import object_store
from research_backup.restore import Restore, Target, check_set
from research_backup.sets import FoundSet, find_sets, mark_verified, pick_set
from research_backup.status import refresh


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python -m research_backup",
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    commands = parser.add_subparsers(dest="command", required=True)
    make = commands.add_parser("create", help="make a set, then remove the expired ones")
    make.add_argument("--no-prune", action="store_true", help="keep every older set")
    commands.add_parser("list", help="the sets, and which are verified")
    check = commands.add_parser("check", help="read a whole set and compare every checksum")
    _set_arguments(check)
    remove = commands.add_parser("prune", help="remove what the retention rule does not keep")
    remove.add_argument("--dry-run", action="store_true", help="only show what would go")

    restore = commands.add_parser("restore", help="restore a set into an empty installation")
    _set_arguments(restore)
    restore.add_argument(
        "--replace-database",
        metavar="NAME",
        help="the database is not empty: delete everything in it first. NAME must be its name",
    )
    restore.add_argument(
        "--merge-objects",
        action="store_true",
        help="the object store is not empty: keep it, and add what is missing or damaged",
    )
    restore.add_argument(
        "--deletions-file",
        type=Path,
        metavar="FILE",
        help="deletions recorded outside the system, applied in addition to the stored ledger",
    )
    restore.add_argument(
        "--skip-communities",
        action="store_true",
        help="do not build the community indexes (it can call a paid model provider)",
    )
    restore.add_argument("--report", type=Path, help="also write the report to this file")
    commands.add_parser("verify", help="check a running installation")
    return parser


def _set_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("set", metavar="SET", help="name of a set, or 'latest'")
    parser.add_argument(
        "--expect-digest", metavar="SHA256", help="refuse the set unless this is its digest"
    )


def _say(line: str) -> None:
    sys.stderr.write(line + "\n")
    sys.stderr.flush()


def _print(result: dict[str, Any]) -> None:
    sys.stdout.write(json.dumps(result, indent=2) + "\n")
    sys.stdout.flush()


def _described(found: FoundSet) -> dict[str, Any]:
    header = found.header
    return {
        "set_id": header.set_id,
        "digest": found.digest,
        "data_as_of": header.data_as_of,
        "schema_revision": header.schema_revision,
        "stored_files": header.objects,
        "encrypted_bytes": header.encrypted_bytes,
        "complete": header.problems == 0,
        "verified": dict(found.verified) if found.verified else None,
    }


def _verified(found: FoundSet, directory: Path, how: str) -> None:
    """Remember that the set works. The folder may be read-only for whoever restores."""
    try:
        mark_verified(found.path, found.digest, how, datetime.now(UTC))
        refresh(directory)
    except OSError as error:
        _say(f"the set is verified, but that could not be noted: {error.strerror}")


def _create(arguments: argparse.Namespace, backup: BackupSettings) -> None:
    settings = get_settings()
    cipher = Age(recipients=backup.recipient_keys)
    created = create(backup, settings, object_store(settings), cipher)
    # Not after an incomplete set: then the older ones may hold the only copy of what is missing.
    removed = [] if arguments.no_prune or created.problems else prune(backup)
    _print(
        {
            **_described(created.found),
            "seconds": created.seconds,
            "deleted_while_running": created.deleted_meanwhile,
            "removed": removed,
        }
    )
    raise_for_problems(created)


def _check(arguments: argparse.Namespace, backup: BackupSettings) -> None:
    chosen = pick_set(backup.directory, arguments.set)
    manifest = check_set(
        chosen, Age(identity=backup.identity), expect_digest=arguments.expect_digest
    )
    if not manifest.problems:
        _verified(chosen, backup.directory, "check")
    _print(
        {
            "set_id": chosen.header.set_id,
            "digest": chosen.digest,
            "intact": True,
            "complete": not manifest.problems,
            "missing_or_damaged_when_made": [
                {key: item[key] for key in ("record", "id", "file")} for item in manifest.problems
            ],
            "stored_files": len(manifest.objects),
            "rows": sum(manifest.database["rows"].values()),
        }
    )


def _restore(arguments: argparse.Namespace, backup: BackupSettings) -> None:
    settings = get_settings()
    directory = backup.directory
    found = pick_set(directory, arguments.set)
    target = Target(
        replace_database=arguments.replace_database,
        merge_objects=arguments.merge_objects,
        deletions_file=arguments.deletions_file,
        skip_communities=arguments.skip_communities,
    )
    work = Restore(
        found, settings, object_store(settings), Age(identity=backup.identity), target, _say
    )
    report = work.run(expect_digest=arguments.expect_digest).as_json()
    _print(report)
    if arguments.report is not None:
        arguments.report.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if report["problems"]:
        raise IncompleteError(
            "the restore finished, but:\n" + "\n".join(f"  {item}" for item in report["problems"])
        )
    _verified(found, directory, "restore")


def _verify() -> None:
    settings = get_settings()
    checks = installation.verify(settings, object_store(settings))
    _print({"checks": [check.as_json() for check in checks]})
    if not all(check.ok for check in checks):
        raise IncompleteError("the installation has problems, see above")


def _run(arguments: argparse.Namespace) -> None:
    if arguments.command == "verify":
        return _verify()
    backup = BackupSettings()
    if arguments.command == "create":
        return _create(arguments, backup)
    if arguments.command == "check":
        return _check(arguments, backup)
    if arguments.command == "restore":
        return _restore(arguments, backup)
    if arguments.command == "prune":
        removed = prune(backup, dry_run=arguments.dry_run)
        return _print({"removed": removed, "dry_run": arguments.dry_run})
    found, unreadable = find_sets(backup.directory)
    return _print({"sets": [_described(item) for item in found], "unreadable": unreadable})


def main(argv: Sequence[str] | None = None) -> int:
    # What this tool writes is for the operator only.
    os.umask(0o077)
    arguments = _parser().parse_args(argv)
    try:
        _run(arguments)
    except ValidationError as error:
        _say("the settings cannot be used: " + "; ".join(item["msg"] for item in error.errors()))
        return 2
    except RefusedError as error:
        _say(f"refused, nothing was changed: {error}")
        return 2
    except IncompleteError as error:
        _say(str(error))
        return 3
    except BackupError as error:
        _say(f"failed: {error}")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
