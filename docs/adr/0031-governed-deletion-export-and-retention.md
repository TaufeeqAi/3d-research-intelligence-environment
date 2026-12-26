# ADR-031: Delete through one audited path in the database, in steps that can be repeated

| Field | Value |
|---|---|
| ID | ADR-031 |
| Title | Governed deletion, project and workspace export, and retention |
| Status | Proposed |
| Date | 2026-12-24 |
| Deciders | Project owner, architecture |
| Milestone | M11 Enterprise release candidate |

## Context

[SEC-DP-5 and SEC-DP-6](../security/security-and-data-governance.md) ask for an export in an open format and for a deletion that reaches canonical records, files, vector entries and projections, and leaves an audit event. Two earlier decisions make this hard on purpose. Evidence and history refuse UPDATE and DELETE through triggers, so that no code can rewrite where a claim came from (invariant I2, [ADR-010](0010-claim-evidence-provenance-model.md)). And the data lives in several stores that share no transaction: PostgreSQL, object storage and Qdrant ([ADR-006](0006-postgresql-canonical-database.md), [ADR-007](0007-qdrant-vector-retrieval.md)).

Papers belong to a workspace and are shared by its projects. The application connects as a role without ownership of the tables and under row-level security ([ADR-017](0017-enforced-tenant-aware-boundaries.md)).

## Problem

How can a project, a workspace or a tenant be removed completely, across stores that fail independently, without giving any code a general way to delete evidence? And what does each of the three deletions remove?

## Decision

1. **One path.** Protected rows are deleted by the database function `purge_rows` only. It is owned by the schema owner, runs with a fixed `search_path`, and takes the identifier of a request and a batch size, nothing else. The tenant comes from the transaction; the target, the approval and the time come from the recorded request, which must be running, at the step that deletes rows, and past its grace period. While it works it holds a marker in the schema `purge_guard`, on which no other role has any privilege, and the triggers let a DELETE pass only when they find the marker of this transaction and this tenant. A session setting must not be used for this: any role can change one.
2. **A recorded request.** A deletion is a row in `deletion_requests`. Its target, its approval and its grace period cannot change after it was made. The database lets the application record a request only for a project or a workspace, in its own tenant (row-level security), in the name of an active person whose role allows it (a trigger). The application has no right to delete a request. A tenant is deleted by the operator command `delete-tenant` only.
3. **What goes and what stays.**
   - _Project_: everything the project owns, its answers, conflicts, hypotheses, proposals, notes, reviews and claims, and the relationships that name one of them. The **papers stay**, with what was extracted from them, the search index and the graph, because they belong to the workspace. Exports of the project and all stored exports of the whole workspace go, because they contain the project's records.
   - _Workspace_: every row, file, index entry and projection of the workspace, including all its projects.
   - _Tenant_: everything, including people, settings, provider keys and the audit trail.
   - The audit events of a deleted project or workspace stay, without their summaries: who did what and when remains, the content does not. The request row stays in all three cases. It holds identifiers, times and counts.
4. **Found, not listed.** Which rows belong to a target is derived from the ownership columns of every table in the catalogue. What the columns do not say is a rule in one table, `purge_guard.extra_rules`. The numbers shown before the confirmation, the deletion and the final check use the same definition. A test fails when a tenant-owned table or an exported column was not classified.
5. **Steps that can be repeated.** A worker takes the request through `stop → files → vectors → rows → verify`. The rows go last, because they are what names everything else. Each step can be run again from its start, and the request keeps its step when something is unavailable. The database refuses to complete a request while a row of its target is left.
6. **Closed first.** The request suspends its target at once. Triggers refuse new work in a suspended workspace or project, whichever code asks. Reading and exporting still work. The worker closes the target again when the deletion starts, through `suspend_deletion_target`, which takes the identifier of a running request: the runtime role needs no right to change a tenant. Before the first file goes, the worker waits until no job, event or export of the target is leased.
7. **Time to change one's mind.** The grace period is a setting, seven days by default. Its clock is the database's. Until it ends, anybody who could have asked for the deletion can cancel it; the cancelled request is kept and the earlier status restored.
8. **Who.** Two permissions: `export_and_delete_projects` for organization administrators and workspace owners, and `export_and_delete_workspaces` for organization administrators. An owner runs the projects of a workspace from start to end, so the owner also ends them; a workspace holds the papers every project shares and is the organization's to remove. The server compares the typed name with the target's name.
9. **A list that survives the database.** A deletion is also written to `deletion-ledger/` in the object storage: before the first file is deleted, when it completes, and when it is cancelled. After a restore, `reapply-deletions` reads that ledger, the requests in the database and, if given, a file kept elsewhere, and deletes again what the backup brought back.
10. **Exports** are ZIP files with JSON Lines, the original PDFs and a manifest with checksums, prepared by a worker from one consistent view, stored for a limited time and downloadable only by somebody who may create them. What is exported is a list of tables and columns that must be complete: a new column makes a test fail until somebody decides.
11. **Retention** is an operator command for a scheduler. It must not be able to remove audit events of the last 90 days, whatever it is configured to do; the database function refuses. Research data has no retention period: people delete it.

The rules in detail, the export format and the operator's instructions are in [Data lifecycle](../architecture/data-lifecycle.md).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| `session_replication_role = replica`, or disabling triggers while deleting | Turns off every rule for a session, including foreign keys, and needs a role that may do it at any time |
| A session setting (`SET app.purging = on`) checked by the triggers | Any role can set it, so any SQL injection could delete evidence |
| A second database role that may delete | Moves the same power into a password the worker holds; nothing would tie it to a recorded request |
| `ON DELETE CASCADE` from the workspace | One statement for a whole workspace: long locks, no resuming, and no counts. It also makes an ordinary DELETE of a parent dangerous |
| Hide the target (soft delete) and stop there | The content is still stored, which is what SEC-DP-6 is about |
| Encrypt per tenant and destroy the key | A good complement for backups. It needs key management this system does not have, and does not remove a project from a shared workspace. Wins when backups must become unreadable before they age out |
| Delete a project's papers when no other project uses them | A paper may be cited, annotated or added to a new project tomorrow, and somebody uploaded it to the library, not to the project. Surprising loss is worse than a paper too many; the workspace can be deleted |
| A second approval by another administrator | Small organizations have one. The grace period, visible to everybody in the workspace, gives the same chance to object. Wins when a customer requires two persons |
| Stream the export directly to the browser | An interrupted download starts everything again, and the checksum would be known only at the end |

## Consequences

**Positive**

- No code, and nobody with the application's database password, can delete evidence without leaving a request behind that names a person who was allowed to ask.
- A crash, a restart or an unavailable store delays a deletion and does not break it.
- A table that another change adds is deleted with its tenant without anybody remembering it, and a test asks whether it belongs in the export.

**Negative / costs**

- `purge_guard.targets` reads the catalogue and builds SQL. It is the most intricate function in the schema, which is why the preview, the deletion and the check share it.
- A deletion takes at least 15 minutes after the request even without a grace period, because work that was running gets that long to end (`RESEARCH_DELETION_SETTLE_SECONDS`).
- Every insert into fifteen tables looks up the status of its workspace.
- Tables that reference each other in a circle are emptied in one statement, so that one step of a very large project takes a long transaction.
- A project deletion makes the stored exports of the whole workspace disappear; they have to be created again.

## Security implications

- **What an attacker with the application's database role can do.** They cannot delete evidence by plain SQL, write a marker, use the path for another tenant's request, change a request's target or shorten its grace period, or finish a request while rows are left. They can record a request in the name of an administrator of a tenant and choose a grace period of zero, because the application records requests for people and the database cannot know who is at the keyboard. The request and its audit trail stay. This is the same trust that row-level security places in the application's `app.tenant_id` setting (ADR-017).
- The export and the deletion are checked in the application service and, for the deletion, by the database again. The answers do not reveal whether a workspace of another tenant exists.
- Five functions run with the owner's rights and can be called by the runtime role: `purge_active`, `deletion_preview`, `purge_rows`, `suspend_deletion_target` and `claim_lifecycle_work`. The first only says whether the current transaction is purging. The next three work for the tenant of the transaction. The last has to find work of every tenant, and returns identifiers only. Nobody else may call them, and all others run with the rights of the caller.
- An export contains no sign-in names, e-mail addresses, provider keys, storage keys or lease data, and nothing of another project except the papers it cites. A download is answered with `no-store` and as an attachment.
- `delete_prefix` of the object storage and the purge of the index accept only prefixes and filters that name a tenant; an empty or shortened one is refused before a request is sent.
- The deletion ledger holds identifiers and times only.

## Operational implications

- The worker carries out deletions and exports; no new service. It needs free disk space for one export (`RESEARCH_EXPORT_SCRATCH_PATH`).
- A runtime role that is created after the migration needs the rights listed in [Data lifecycle](../architecture/data-lifecycle.md) §3.
- `apply-retention` belongs in a daily schedule. `list-deletions --open` shows requests that wait, with their last error; one that retries for hours needs somebody to look.
- `reapply-deletions` is a required step after every restore, before people come back. Run it regularly as well: it also removes a file that a stalled process wrote after a deletion had finished.
- Buckets that keep versions need a lifecycle rule for earlier versions, and all buckets one for incomplete multipart uploads. Backups should leave out `tenants/*/workspaces/*/exports/`.
- Backups age out on their own schedule (SEC-DP-4). Until then they hold deleted data, and the answer to a person who asks has to say so.

## Migration implications

Revision 0009 adds two tables, the schema `purge_guard` and its functions, and replaces the DELETE part of the triggers of protected tables. It changes no data. The downgrade restores the triggers as they were and drops the request records; the ledger in the object storage remains.

A new tenant-owned table needs a line in `lifecycle_catalog.py` (exported or not, and as what it is counted), and an extra rule when its rows belong to a project without a `project_id`.

## Validation criteria

- [x] The application role cannot delete evidence, forge the marker, or use the path without a request, for another tenant, too early or for another target (`tests/integration/test_deletion_rules.py`).
- [x] After each kind of deletion no table, file or index entry mentions the target, and everything next to it is unchanged (`tests/integration/test_deletion.py`, with a row in every tenant-owned table).
- [x] A crash or an unavailable store at every single call of a deletion ends in the same result (`tests/integration/test_deletion_recovery.py`).
- [x] An unclassified table or column fails a test (`tests/unit/test_export_archive.py`, `tests/integration/test_deletion_rules.py`).
- [x] A restored database is cleaned from the ledger, and a cancelled deletion is not carried out again (`tests/integration/test_lifecycle_operator.py`).
- [x] An export has everything its scope promises, nothing of another project or tenant, and correct checksums (`tests/integration/test_export.py`).
- [x] The same on S3-compatible storage and a Qdrant server (`tests/integration/test_lifecycle_services.py`, run when the services are named).

## Reconsider when

- A deletion of a real workspace takes longer than a day, or its largest single transaction blocks people for more than a minute.
- Legal review sets periods or a proof of deletion this design cannot give, for example unreadable backups.
- A customer requires approval by two persons.

## Related documents

- [Data lifecycle](../architecture/data-lifecycle.md)
- [Security and data governance](../security/security-and-data-governance.md)
- [ADR-010: Claim, evidence and provenance model](0010-claim-evidence-provenance-model.md)
- [ADR-017: Enforced tenant-aware boundaries](0017-enforced-tenant-aware-boundaries.md)
- [ADR-018: Durable jobs and transactional outbox](0018-durable-jobs-and-transactional-outbox.md)
