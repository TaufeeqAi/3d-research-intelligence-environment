# Data lifecycle: export, deletion and retention

How data leaves the system: exported by a person, deleted on request, or removed because its period is over. The decisions and their reasons are in [ADR-031](../adr/0031-governed-deletion-export-and-retention.md). The requirements are SEC-DP-5, SEC-DP-6 and SEC-ID-6 in [Security and data governance](../security/security-and-data-governance.md).

## 1. Who may do what

| Action | Who | Where |
|---|---|---|
| Export or delete a project | Organization administrator, workspace owner | Project → Data |
| Export or delete a workspace | Organization administrator | Workspace → Export and deletion |
| Cancel a deletion | Whoever may ask for it | The notice above every page of the target |
| See that something will be deleted | Everybody who can open the workspace | The same notice |
| Delete a tenant, cancel that | Operator | `delete-tenant`, `cancel-tenant-deletion` |
| Apply retention, re-apply deletions | Operator | `apply-retention`, `reapply-deletions` |

The permissions are `export_and_delete_projects` and `export_and_delete_workspaces`. An owner runs the projects of a workspace from start to end; the workspace itself holds the papers every project shares, so removing it is the organization's decision.

## 2. What a deletion removes

| | Project | Workspace | Tenant |
|---|---|---|---|
| Records of the project: answers and their citations, searches, conflicts, hypotheses, proposals, notes, reviews, coverage, its own claims | deleted | deleted | deleted |
| Relationships that name a claim, conflict, hypothesis or proposal of the project, with their evidence and graph edges | deleted | deleted | deleted |
| Papers, versions, PDF files, passages, and the claims, results and entities extracted from them | **stay** | deleted | deleted |
| Search index entries (Qdrant), chunks, graph and GraphRAG projections | **stay** | deleted | deleted |
| Stored exports | those of the project, and **all exports of the whole workspace** | deleted | deleted |
| Jobs and undelivered events | those of the project | deleted | deleted |
| Evaluation runs whose inputs name the target | deleted | deleted | deleted |
| People, roles, model settings, sealed provider keys | stay | stay | deleted |
| Audit events | stay, **without their summaries** | stay, without their summaries | deleted |
| The record of the deletion: identifiers, times, counts | stays | stays | stays |

Papers belong to the workspace, and several projects use the same paper. That is why they stay when a project goes, even if no other project uses them now; the dialog says how many. A paper selected into another project, and everything other projects recorded about it, is not touched.

A stored export of the whole workspace contains the records of the project, so it goes with the project. Other exports can be created again.

There is no cache and no workflow checkpoint outside PostgreSQL today: Redis holds only how many requests a tenant and a person sent, under their identifiers, and forgets it within an hour ([ADR-034](../adr/0034-request-limits-and-web-protection.md)); research runs keep their state in `research_runs`. When one is added, it needs a step of its own in the deletion (`DeletionStep`) and a check at the end.

### Counts before the confirmation

`GET .../deletion-preview` returns `removed` and `kept`, counted now with the same definition the deletion uses. Tables a person does not know are added up as "supporting records".

## 3. How a deletion runs

```text
POST .../deletion {confirm_name}
  │  checks: permission, typed name, no other deletion of the target open
  │  target suspended: readable and exportable, nothing new accepted
  ▼
pending ── cancel ──► cancelled   (earlier status restored)
  │  grace period over (RESEARCH_DELETION_GRACE_DAYS)
  ▼
running
  1 stop     ledger entry; queued jobs and events dropped; wait for leased work
  2 files    objects under the target's prefix, and exports that contain the target
  3 vectors  index entries, in every collection of this installation
  4 rows     purge_rows in batches, each in a transaction of its own
  5 verify   look in every store again; the database refuses to complete if a row is left
  ▼
completed    ledger entry; audit event `deletion.completed` with the counts
```

- **Interruptions.** A worker leases the request. When it dies, the lease runs out (`RESEARCH_WORKER_LEASE_SECONDS`, 5 minutes) and another worker repeats the step. When a store does not answer, the request keeps its step, `last_error` says what kind of error it was, and the next attempt follows after 30 seconds, doubling up to an hour.
- **Work that was running.** A deletion starts at the earliest `RESEARCH_DELETION_SETTLE_SECONDS` after the request, also with a grace period of zero. Before the first file goes, it waits for leased jobs, events and exports of the target. An index worker that wrote vectors looks once more whether their paper still exists, and removes them if it does not.
- **Rows that refuse a DELETE.** Evidence and history still refuse UPDATE and DELETE. Only `purge_rows` gets through, for a recorded request that is at this step and past its grace period. [ADR-031](../adr/0031-governed-deletion-export-and-retention.md) describes the mechanism and what it does not protect against.
- **The index server.** A Qdrant server whose disk is slow answers a delete before it has carried it out. The step counts as done only when the server says "completed", and is repeated otherwise.

### Rights of the runtime role

The migration grants them by name to the roles that already work with the outbox. A role created later needs exactly these, besides those of the [data platform](data-platform.md):

| On | Right |
|---|---|
| `deletion_requests`, `data_exports` | `SELECT`, `INSERT`, `UPDATE`; no `DELETE` |
| `purge_active`, `deletion_preview`, `purge_remaining`, `purge_rows`, `suspend_deletion_target`, `deletion_request_allowed`, `claim_lifecycle_work` | `EXECUTE` |

Nothing here is granted to `PUBLIC`, and the schema `purge_guard` belongs to the owner alone. `purge_audit_events` can be called by the owner only.

### Adding a table

`purge_guard.targets` finds every table with ownership columns, so a new table is deleted with its workspace or tenant without a change. `test_every_tenant_owned_table_says_what_a_deletion_and_an_export_do_with_it` fails until the table has a line in `backend/app/infrastructure/postgres/lifecycle_catalog.py`:

1. the name of the group a person sees in the counts;
2. what a project deletion does with it. If its rows belong to a project but have no `project_id`, the migration also adds a rule to `purge_guard.extra_rules`;
3. whether an export contains it, and which columns it leaves out. An exported table also needs a selection for project exports in `backend/app/infrastructure/postgres/exports.py`.

## 4. Export format

A ZIP file (ZIP64 when needed). Format name `research-intelligence-export`, `schema_version` `1.0`. A new optional field or file raises the second number; anything that breaks a reader raises the first.

| Path | Content |
|---|---|
| `manifest.json` | What is in the archive, see below. Written last |
| `README.txt` | The same in plain words, for whoever finds the file in ten years |
| `records/<type>.jsonl` | One record per line, UTF-8 JSON. The type is the table's name, for example `papers`, `source_spans`, `claims`, `claim_evidence`, `results`, `hypotheses`, `research_runs` |
| `records/people.jsonl` | `id` and `display_name` of the people named in exported records |
| `files/<title>-<asset id>.pdf` | The original file, byte for byte |

```json
{
  "format": "research-intelligence-export",
  "schema_version": "1.0",
  "application_version": "…",
  "exported_at": "2026-12-24T10:00:00+00:00",
  "scope": { "kind": "project", "workspace_id": "…", "project_id": "…" },
  "counts": { "papers": 12, "claims": 340, "files": 12, "people": 3 },
  "files": { "records/papers.jsonl": { "sha256": "…", "size_bytes": 4711 } },
  "missing_files": [{ "asset_id": "…", "problem": "not in the store" }]
}
```

- **Values.** Identifiers are strings. Times are ISO 8601 in UTC. A reported number is a string with the digits of the paper: `"94.10"` stays `"94.10"`.
- **Files.** `document_assets.jsonl` has the SHA-256 of each original and says which paper version it belongs to; the end of the file name is its `id`. A file that is missing or damaged in the store does not stop the export. It is listed in `missing_files`, counted, and shown in the interface.
- **A workspace export** has every record of the exported types.
- **A project export** has what the project owns, its papers with everything extracted from them, and what its records cite. When a cited paper is no longer in the project, its bibliographic record, the cited passage and the claim or result are included, its file is not. Notes, reviews and claims of other projects are never included. So an identifier can name a record that is not in the archive.
- **Never included:** sign-in names, e-mail addresses, roles, provider keys, model settings, the audit trail, storage locations, error messages of providers, and what is computed from the records (chunks, vectors, graph).

An export is read in one read-only transaction with a consistent view, in pages, and files are copied in blocks, so memory does not grow with the size. It needs free disk space of its own size while it is prepared. One export per target is prepared at a time, three attempts are made, and one with more original files than `RESEARCH_EXPORT_MAX_BYTES` fails at once.

A finished export can be downloaded for `RESEARCH_EXPORT_KEEP_HOURS` by people who may create it, not only by the person who did. Then a worker deletes its file. Asking, finishing, each download, failing and expiring write audit events with counts and the checksum.

**In the desktop app** the page uses the same kind of download as the Markdown and CSV exports, and no native command or permission was added. The archive is collected in memory first, so for exports of several gigabytes use a Chromium browser, which writes directly to disk.

## 5. Retention

`apply-retention` is for a daily schedule. `--dry-run` only counts.

```bash
pnpm api:cli apply-retention --dry-run
pnpm api:cli apply-retention
```

| What | Setting | Default |
|---|---|---|
| Files of expired exports | `RESEARCH_EXPORT_KEEP_HOURS` | 72 hours. A worker does this as well; the command helps when none runs |
| Records of expired and failed exports | `RESEARCH_RETENTION_OPERATIONAL_DAYS` | 30 days |
| Delivered outbox events | `RESEARCH_RETENTION_OPERATIONAL_DAYS` | 30 days |
| Audit events | `RESEARCH_RETENTION_AUDIT_DAYS` | 730 days, at least 91 |

> **These periods are engineering defaults, not legal advice.** They need legal review before production (SQ-3): some laws ask for a longer audit trail, others for a shorter one.

The database refuses to remove audit events of the last 90 days, whatever the setting says. When events were removed, an audit event in their tenant says how many and up to when. Undelivered outbox events, records of deletions and research data have no period and are never removed by this command. Traces, metrics and logs are kept by the systems that collect them (SEC-OB-4).

## 6. Operator commands

All of them print one JSON object per line, run with the schema owner's connection (`RESEARCH_MIGRATION_DATABASE_URL`), and use `pnpm api:cli <command>`, or `python -m app.cli <command>` in the container.

| Command | What it does |
|---|---|
| `delete-tenant --tenant-id ID` | Shows the name and the counts. Changes nothing |
| `delete-tenant --tenant-id ID --confirm-name "Example Lab"` | Suspends the tenant at once, so nobody can sign in, and deletes it after the grace period |
| `cancel-tenant-deletion --tenant-id ID` | Calls it off during the grace period |
| `list-deletions` | Every deletion on record. The output can be kept outside the system and given to `reapply-deletions` |
| `list-deletions --open` | Those that wait or run, with their step, attempts and last error |
| `reapply-deletions [--ledger-file FILE] [--dry-run]` | Deletes again what a restored backup brought back |
| `apply-retention [--dry-run]` | See above |

A deletion that keeps failing: `list-deletions --open` shows the step and the kind of error, the worker's log the details. Repair the store; nothing else has to be done, the next attempt continues. `attempts` never leads to giving up.

## 7. After restoring a backup

A backup holds what was deleted after it was made. Backups are not changed; they age out on their own schedule (SEC-DP-4). Until then a deleted project still exists in them, and an answer to a person who asked for deletion has to say so.

**Every restore of the database or of the object storage must be followed by this, before people come back:**

```bash
pnpm api:cli reapply-deletions --dry-run
pnpm api:cli reapply-deletions
```

It exits with 1 when something could not be deleted; run it again until it exits with 0. It takes deletions from three places, and any one of them is enough:

1. `deletion-ledger/<request id>.json` in the object storage, written before the first file of a target goes. This covers a restored **database**.
2. The table `deletion_requests`. This covers a restored **object storage**.
3. `--ledger-file`, lines printed by `list-deletions` and kept elsewhere. This covers restoring **both** from the same moment. Store that output with every backup, or daily next to the backups.

Cancellations are applied first, so that a request that was pending in the backup and cancelled since does not run. A worker looks into the ledger as well before it starts a pending request.

The command can be run at any time and finds nothing to do on a healthy system. Run it weekly: it also removes a file or index entry that a stalled process wrote after a deletion had finished.

## 8. Object storage settings

- **Versioned buckets.** A delete only hides an object there. Add a lifecycle rule that removes noncurrent versions and expired delete markers, with a period not longer than that of the backups.
- **Incomplete multipart uploads.** An upload that was cut off leaves parts no listing shows. Add a rule that aborts them after a day.
- **Backups** should leave out `tenants/*/workspaces/*/exports/`: exports are copies, and a restored file of an expired export has no record that would delete it. Backups should include `deletion-ledger/`.
- **`deletion-ledger/`** must not have an expiry rule shorter than the oldest backup.

## 9. API

| Request | Answer |
|---|---|
| `GET /workspaces/{w}/deletion-preview`, `GET /workspaces/{w}/projects/{p}/deletion-preview` | Name, `removed`, `kept`, `grace_seconds` |
| `POST /workspaces/{w}/deletion`, `POST /workspaces/{w}/projects/{p}/deletion` with `confirm_name` | 202 and the request; 422 when the name does not match; 409 when one is open |
| `GET /workspaces/{w}/deletions` | Deletions of the workspace and its projects, for its readers |
| `GET /deletions` | Deletions in the caller's organizations, for administrators: also of workspaces that are gone |
| `POST /workspaces/{w}/deletions/{id}/cancel` | The cancelled request; 409 when it has begun |
| `POST /workspaces/{w}/exports`, `POST /workspaces/{w}/projects/{p}/exports` | 202 and the export; 409 when one is being prepared |
| `GET /workspaces/{w}/exports`, `GET /workspaces/{w}/exports/{id}` | State, counts, size, checksum, expiry |
| `GET /workspaces/{w}/exports/{id}/content` | The ZIP file, `no-store` |

## 10. Verification

| Test | What it shows |
|---|---|
| `backend/tests/integration/test_deletion_rules.py` | Attacks on the database path with the application's role; its rights; the catalogue and the schema agree |
| `backend/tests/integration/test_deletion.py` | Each kind of deletion with a row in every tenant-owned table; permissions; cancelling; suspended targets |
| `backend/tests/integration/test_deletion_recovery.py` | A crash at every single call, stores that do not answer, lost leases, files that arrive late |
| `backend/tests/integration/test_export.py`, `backend/tests/unit/test_export_archive.py` | Completeness, isolation between projects and tenants, no secrets, expiry, bounded reading |
| `backend/tests/integration/test_lifecycle_operator.py` | Tenant deletion, retention, and re-applying from each of the three sources |
| `backend/tests/integration/test_lifecycle_services.py` | The same against S3-compatible storage and a Qdrant server. It runs when `RESEARCH_TEST_S3_*` and `RESEARCH_TEST_QDRANT_URL` are set |
| `apps/web/src/test/dataLifecycle.test.tsx` | The dialogs, notices and downloads |
