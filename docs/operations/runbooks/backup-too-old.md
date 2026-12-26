# The backup is too old

**Alerts:** `BackupTooOld`, `BackupStatusUnreadable` (critical), `BackupNotVerified` (warning)

## What it means

- `BackupTooOld`: the last complete backup is older than 26 hours. A backup is made every day.
- `BackupStatusUnreadable`: the API cannot read the file in which the backup job records its last run. Nobody would notice if backups stopped.
- `BackupNotVerified`: the last backup was not verified. It may not be restorable.

## What people notice

Nothing. But if something is lost now, everything since the last backup is lost with it.

## Check

1. The status file, at the path in `RESEARCH_BACKUP_STATUS_FILE` of the API. The format is in [Observability](../observability.md#backup-status-file):

   ```json
   { "last_success_at": "2026-12-24T02:00:11Z", "set_id": "...", "verified": true }
   ```

2. Did the backup job run, and what did it say? `last_attempt` in the same file tells whether the last run failed, and why. How it is started: [Backup and restore](../backup-and-restore.md).
3. Is there room where backups are written?

## Fix

- The job failed: remove the cause and run it now. Do not wait for the next night.
- The file is missing or cannot be read: check that the job writes it and that the API may read it. In a container, the file has to be mounted.
- Not verified: run the verification ([Backup and restore](../backup-and-restore.md)). If it fails, treat it as if there were no backup and make a new one.

Do no upgrade, migration or other risky work until there is a verified backup.

## Escalate

When no backup can be made today, or a verification failed.
