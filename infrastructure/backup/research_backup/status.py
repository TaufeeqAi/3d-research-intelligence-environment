"""``status.json`` in the backup folder: what monitoring reads.

It answers "when did a backup last succeed, which set was it, and is it known to work" without
the key and without listing the folder. ``last_success_at``, ``set_id`` and ``verified`` are what
the API exports as metrics (RESEARCH_BACKUP_STATUS_FILE); a failed run leaves them as they are. The
fields are documented in docs/operations/backup-and-restore.md; they are only ever added to.
"""

import json
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path
from typing import Any

from research_backup.sets import FoundSet, find_sets, write_durably

STATUS = "status.json"


def read_status(directory: Path) -> dict[str, Any]:
    try:
        value = json.loads((directory / STATUS).read_bytes())
    except OSError, ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def record_attempt(
    directory: Path,
    *,
    started_at: datetime,
    finished_at: datetime,
    error: str | None,
    created: FoundSet | None = None,
) -> None:
    """After every run, also a failed one. ``last_success`` keeps the last good set."""
    status = read_status(directory)
    status["last_attempt"] = {
        "started_at": started_at.isoformat(),
        "finished_at": finished_at.isoformat(),
        "ok": error is None,
        "error": error,
        "set_id": created.header.set_id if created else None,
    }
    if created is not None and error is None:
        status["last_success"] = {
            "finished_at": finished_at.isoformat(),
            "set_id": created.header.set_id,
            "digest": created.digest,
            "data_as_of": created.header.data_as_of,
            "schema_revision": created.header.schema_revision,
            "objects": created.header.objects,
            "encrypted_bytes": created.header.encrypted_bytes,
        }
    _write(directory, status)


def refresh(directory: Path) -> None:
    """After sets were checked or removed."""
    _write(directory, read_status(directory))


def _write(directory: Path, status: dict[str, Any]) -> None:
    found, unreadable = find_sets(directory)
    verified = [item for item in found if item.verified is not None]
    newest: Mapping[str, Any] = (verified[-1].verified if verified else None) or {}
    success = status.get("last_success")
    if isinstance(success, dict):
        success["verified"] = any(item.header.set_id == success.get("set_id") for item in verified)
        status |= {
            "last_success_at": success["finished_at"],
            "set_id": success["set_id"],
            "verified": success["verified"],
        }
    status |= {
        "format": 1,
        "last_verified": {
            "set_id": verified[-1].header.set_id,
            "verified_at": newest.get("verified_at"),
            "how": newest.get("how"),
        }
        if verified
        else None,
        "sets": {
            "readable": len(found),
            "unreadable": len(unreadable),
            "oldest": found[0].header.set_id if found else None,
            "newest": found[-1].header.set_id if found else None,
        },
    }
    write_durably(directory / STATUS, (json.dumps(status, indent=2) + "\n").encode())
