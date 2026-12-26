# ADR-032: Encrypted backup sets, restore and the restore drill

| Field | Value |
|---|---|
| ID | ADR-032 |
| Title | Encrypted backup sets, restore and the restore drill |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Principal architecture (pending approval), product owner (targets for recovery time and point) |
| Milestone | M11 Security and reliability hardening |

## Context

PostgreSQL is the canonical database (ADR-006). Uploaded papers and the stored outputs of parsing and extraction are in object storage, and records point to them by key and checksum. The search index (ADR-007), the knowledge graph (ADR-008) and the community index (ADR-013) are derived from both and can be built again. SEC-DP-4 requires backups that are encrypted, tested by a scheduled restore drill and kept for a defined period, and the M11 exit gate requires a demonstrated restore. The system is self-hosted, often on one machine with Docker Compose, on Linux or Windows, against any S3-compatible store.

## Problem

How is the canonical data backed up so that the database and the files fit together, nobody who gets hold of a backup can read it, and an operator under stress can restore it and know that the result works?

## Decision

**What a set holds**

- A backup is a *set*: one folder with a `pg_dump` archive in custom format, every stored file, and a manifest. Each set is complete on its own.
- The manifest records the moment the data is from, the schema revision, the row count of every table, the key, size and SHA-256 of every file, the roles, and the rules of the schema as text: row-level security, policies, triggers, constraints, indexes, functions, owners and privileges.
- The rows of derived tables are left out. A restore builds them again.
- Roles are recorded without their passwords. The credentials master key (ADR-027) and the backup key must not be in a set.

**Consistency without stopping the application**

- The database is read first, in one snapshot shared by the dump and the counts; then all files are copied. The application writes a file before the record that refers to it, so every record in the set has its file.
- A file that is missing although a record refers to it is looked up again for a minute, because a deletion may be running. If the record goes too, the file is noted as deleted. If it stays, the set is kept but marked incomplete, the command ends with an error, and the set does not count as the last success.

**Encryption**

- Everything except `set.json` is encrypted with [age](https://age-encryption.org) for one or more X25519 public keys, in the stream: plain data must not touch the disk. `set.json` holds times, counts, sizes and checksums of the encrypted files and nothing about tenants.
- The host that makes backups has only the public keys. It cannot read its own backups. The private key is needed to check and to restore, and is kept elsewhere.
- The SHA-256 of `set.json` is the *digest* of the set. It covers every file. It is reported when a set is made and can be required by `restore --expect-digest`.

**Restore**

- The restore must refuse before its first change: a set that is damaged, incomplete on disk or not readable with the key; a schema revision that this code does not know; a database that is not empty, unless its name is given with `--replace-database`; a file store that is not empty, unless `--merge-objects` is given; other connections to the database; a runtime role that could bypass row-level security.
- The database is loaded in one transaction. Row counts and the rules of the schema are then compared with the manifest, before any migration runs.
- After that: files, migrations, deletions made since the backup (`reapply-deletions`), search index, graph, community indexes.
- The restore must then check the result and name what fails: every file is there with its checksum, every quoted passage still stands where it says, row-level security is on for every table with tenant data and holds when the runtime role tries, the graph matches its records, a quoted passage is found by search with its page, and the stored provider keys can be opened.

**Retention**

- The newest set of each of the last 7 days, 4 weeks and 6 months is kept (configurable). Whatever the numbers, pruning must not remove the newest set, the newest complete set or the newest *verified* set. A set is verified when it was decrypted and read completely, or restored without a problem.

**The drill**

- `infrastructure/backup/drill.py` starts an installation of its own in containers, fills two tenants through the API, makes a backup while papers are processed, destroys the volumes, restores, and compares what each tenant sees before and after. It also tries what must be refused, and restores over an installation that lost a file. It runs weekly in CI and on changes to the backup, the migrations or the storage code.
- The CI drill proves the procedure. That a *particular* backup can be restored is proved by restoring it: an operator does this with a real set at least once a quarter and before each release.

**Targets** (proposed; the product owner decides)

- Recovery point: at most **24 hours** of work lost, with the daily schedule. An hourly schedule gives one hour, at the cost of a full copy each time.
- Recovery time: at most **4 hours** from the decision to restore to a working API, for a library of up to about 10,000 papers. The measured times are in [Backup and restore](../operations/backup-and-restore.md#7-drill-log): about three minutes for the drill's small installation. For a library of the size above the target is not proven: on the slow disk of the drill it could be missed.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Continuous archiving of the write-ahead log (pgBackRest, WAL-G) with point-in-time recovery | Loses minutes instead of a day, but is a service to run and watch, needs access to the server's data directory, does not cover the files, and restores a whole cluster of the same version. It wins when a day of work is too much to lose. |
| Snapshots of a managed database and versioned buckets | The right choice on a cloud that has them, in addition to this. They stay inside one provider account and are not there for self-hosted installations. |
| restic or Borg over a dump folder and a copy of the bucket | Deduplicates well. Needs the plain dump on disk first, a repository that every backup can also read and prune with the same key, and still leaves consistency, comparison and restore to be written. It wins when full copies get too large. |
| GPG | As well known as age, with key handling and defaults that are easy to get wrong. |
| Server-side encryption of the backup bucket only | Protects against a stolen disk, not against somebody with access to the bucket. |
| Sharing unchanged files between sets | Files never change, so this would save most of the space. Then one damaged file harms every set, and pruning has to know what other sets use. It wins when the size of the files, not the database, decides the cost. |
| Backing up the search index and the graph | They would have to be from the same moment as the database, and a mismatch is invisible. Building them again takes minutes at the present scale. |

## Consequences

**Positive**

- A backup host that is broken into gives away no backup.
- A restore ends with proof, or with a list of what is wrong.
- Everything runs the same on Linux and Windows hosts with Docker and needs no service.

**Negative / costs**

- Every set is a full copy of all files. The space is about the size of the stored files times the number of sets kept.
- Up to a day of work is lost, with the default schedule.
- Without the private key every backup is worthless. This is intended and cannot be repaired.
- Rebuilding community indexes with a model costs money; `--skip-communities` leaves them out.
- The tool is built from the same commit as the application and has to be released with it.

## Security implications

- SEC-DP-2 and SEC-DP-4 are covered for backups. SEC-TI-3 is checked after every restore, by the catalog and by trying.
- A set holds every tenant's papers. Whoever has the private key and the sets can read all of them; both must not be in one place.
- Encryption with a public key does not say who made a set. Somebody who can write to the backup storage could place a set of their own there. Its digest would differ from the one that was reported: keep the digests where the backup storage cannot change them, and use `--expect-digest` when in doubt. Storage that allows adding but not changing (object lock) protects against deletion.
- The tool connects as the owner of the schema, which is exempt from row-level security. It needs read access to every tenant for a backup, runs on demand and is not reachable from the network.
- Deleted data stays in older sets until they age out: about six months with the default retention, longer for the newest verified set if no later one is ever verified. A restore brings deleted data back until the deletions are applied again, which is a step of the restore.

## Operational implications

- [Backup and restore](../operations/backup-and-restore.md) is the runbook. `status.json` in the backup folder tells monitoring when a backup last succeeded and whether a set is verified.
- Copying the sets to another place is the operator's part. A set is published by renaming its folder when it is complete, so any copy tool can run at any time.

## Migration implications

- No change to the application's data. Sets carry a format number; a later tool must keep reading the formats that are still kept, or say which version can.
- A set of an older schema is migrated after it was restored and compared. A set of a newer schema is refused.
- Moving to continuous archiving later replaces the dump, not the files, the manifest or the checks.

## Validation criteria

- [x] A set made while papers are processed is restored into empty containers, and every tenant sees what it saw before: the restore drill.
- [x] A changed file, a missing file, a wrong key, a foreign header and a wrong digest are refused with the target untouched: the restore drill, `backend/tests/unit/test_backup_sets.py`.
- [x] A stored file that is missing is reported by the next backup, which then does not count as a success: the restore drill.
- [x] A restore over a damaged installation happens only when the database is named, and writes only the files that are missing or damaged: the restore drill, `test_a_merge_keeps_what_is_intact_or_newer_and_replaces_what_is_damaged`.
- [x] Pruning never removes the newest verified set: `test_the_newest_verified_set_is_never_removed`.
- [x] A backup without a public key is refused: `test_a_backup_without_a_public_key_is_refused`.
- [ ] A real set of a production installation was restored within the recovery time target.
- [ ] The recovery time was measured with a library of thousands of papers.

## Reconsider when

- A day of lost work is not acceptable, or the business needs a restore to a chosen moment.
- A backup takes longer than two hours, or the sets take more space than the operator can keep.
- The measured recovery time exceeds half of the target.

## Related documents

- [Backup and restore](../operations/backup-and-restore.md)
- [Failure modes](../operations/failure-modes.md)
- [Security and data governance](../security/security-and-data-governance.md)
- [ADR-006: PostgreSQL as the canonical database](0006-postgresql-canonical-database.md)
- [ADR-018: Durable jobs and the transactional outbox](0018-durable-jobs-and-transactional-outbox.md)
- [ADR-027: Provider keys and a model per task](0027-provider-keys-and-a-model-per-task.md)
