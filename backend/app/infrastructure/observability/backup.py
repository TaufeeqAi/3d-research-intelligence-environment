"""Reads what the backup job says about its last run.

The backup job writes one small JSON file at the end of every run. The API reads it when metrics
are exported, so the age of the last backup is known to the alert rules without giving the
backup job access to the telemetry pipeline. The contract is in docs/operations/observability.md:

    {"last_success_at": "2026-12-24T02:00:11Z", "set_id": "...", "verified": true}

``set_id`` identifies the backup for a person; it is never a metric label.
"""

import json
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

_MAX_BYTES = 64 * 1024


@dataclass(frozen=True, slots=True)
class BackupStatus:
    last_success_at: datetime
    verified: bool


def read_backup_status(path: Path) -> BackupStatus | None:
    """The last complete backup, or None when the file is missing or is not what was agreed."""
    try:
        if path.stat().st_size > _MAX_BYTES:
            return None
        content = json.loads(path.read_text(encoding="utf-8"))
        finished = datetime.fromisoformat(content["last_success_at"])
        verified = content["verified"]
    except (OSError, ValueError, KeyError, TypeError):  # fmt: skip
        return None
    # A time without a zone could be hours off, which is what the alert measures.
    if finished.tzinfo is None or not isinstance(verified, bool):
        return None
    return BackupStatus(finished, verified)
