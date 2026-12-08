# Canonical Data Platform

| Field | Value |
|---|---|
| Document | Canonical Data Platform |
| Version | 1.0 |
| Date | 2026-12-08 |
| Owner | Scientific data architecture |
| Status | Implemented (milestone M2) |
| Related | [Scientific Ontology](../research/scientific-ontology.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md), [Security and Data Governance](../security/security-and-data-governance.md), ADR-005, ADR-006, ADR-010, ADR-017, ADR-018 |

This document explains how the scientific ontology is stored and protected: where each rule is enforced, how a request reaches the database, and what to do when the schema changes. The ontology says *what* must be true. This document says *how* the system keeps it true.

---

## 1. What exists

- **69 tables** covering every group in ontology §8, created by migration `0002`.
- **Tenant isolation** by PostgreSQL row-level security on all 66 tenant-owned tables.
- **Invariants in the database**: immutability of evidence and history, the review lifecycle, and the cross-row rules I1, I3, I4, I5 and I8, enforced by constraints and triggers.
- **A working path with no model involved**: a publication can be registered, versioned, given a parse run, evidence spans and claims, and those claims can be reviewed and corrected, through the HTTP API.
- **An audit trail and a transactional outbox** written in the same transaction as every change.

What is **not** built yet, and arrives with the milestone that needs it:

| Not yet built | Arrives with |
|---|---|
| File upload, storage and parsing. A version is registered by the SHA-256 of its file; the bytes are not stored. | M3 |
| Checking a span against stored parse output (locator rules R1, R3–R5). Spans entered through the API are trusted input from an authenticated researcher. | M3 |
| Machine verification (`machine_verified`). Only human review is available. | M3 |
| Services and endpoints for experiments, results, entities, relationships, conflict assessments and hypotheses. Their tables and database rules exist and are tested. | M3, M5, M7 |
| OIDC sign-in. Only the development sign-in exists, and it cannot start in staging or production. | M11, or earlier if a shared deployment is needed |
| The worker that delivers outbox events, and governed deletion of papers and assets. | M3, M11 |

---

## 2. Where each rule is enforced

A rule is enforced at the lowest layer that can express it, and again above it where a clear error message helps the user. The database is the last line: its rules hold even if the application has a bug or is bypassed.

| Rule | Database | Domain and services |
|---|---|---|
| **I1** Accepted items taken from a paper have confirmed supporting evidence from the same paper version | Deferred constraint triggers on `claims`, `research_questions`, `results` and their evidence tables | `require_acceptable` before a review; rejecting the last support moves the claim to `disputed` |
| **I2** Evidence, assets, parse runs and history are immutable | `forbid_change` triggers (update and delete); finished extraction runs frozen | No update methods exist |
| **I3** A version's `content_hash` never changes and equals its primary asset's hash | Column trigger; deferred check that the primary asset exists and matches | Version registration is idempotent on the hash |
| **I4** A relationship has the basis it claims | Check constraints; deferred trigger for the evidence basis | With the relationship services (M5) |
| **I5** No reference crosses tenants or workspaces | Composite foreign keys that include `tenant_id` and `workspace_id`; row-level security; typed-reference trigger | The tenant comes only from the authenticated principal |
| **I6** Extracted items name their extraction run | Check constraint | With extraction (M3) |
| **I8** An accepted hypothesis can be falsified | Check constraint; deferred trigger for the criterion | With the hypothesis services (M7) |
| **I9** Conflicts are assessed between claims or results | Check constraint; no paper-to-paper predicate exists | — |
| **I11** No field is a probability of truth | Unit test over all column names | — |
| **I13**, **I14** Copied values cite their source; stated conditions have evidence | Check constraints | — |
| **Review lifecycle** (ontology §5.2) | Trigger: items start `proposed`; only listed transitions | `can_transition`; who may make which transition |
| **No in-place edits** (decision OQ-4) | Column-immutability triggers on claims, results, questions, relationships and evidence links | `ClaimService.correct` creates a superseding claim |

Deferred checks run at commit. A transaction may therefore insert a claim and its evidence in any order, but it cannot commit a state that breaks a rule.

---

## 3. Tenant isolation

1. The API resolves the caller to a `Principal` (user, tenant, role per organization). The tenant is never read from a request.
2. Every unit of work opens one transaction and runs `set_config('app.tenant_id', <tenant>, true)`. The setting lasts for that transaction only.
3. Every tenant-owned table has a policy `tenant_id = app_current_tenant()` for reading and writing. Without the setting, the application role sees nothing and can write nothing.
4. The application role (`research_app`) does not own the tables and cannot bypass row-level security. The schema owner (`research_owner`) is exempt and is used only by migrations and operator commands.
5. Composite foreign keys make cross-tenant references impossible even for the schema owner.

One function reads across tenants: `resolve_principal(issuer, subject)`. It is needed to find out which tenant an identity belongs to, and it returns only identifiers and status.

Trigger functions that check invariants run with the owner's rights, so row-level security cannot hide the rows they need. They only raise an error or stay silent.

**Consequences to remember.** A tenant cannot be created by the application: use the operator command (§6). A background worker that must read several tenants (the outbox relay) will need its own role and policy; that decision belongs to M3.

---

## 4. How a request is handled

```text
HTTP request
  → api/dependencies.get_principal     who is calling (development sign-in today)
  → api/routes/*                       request shape → command
  → application/*/service              permission check, domain rules, one unit of work
      → domain/*                       pure models and rules, no framework imports
      → application/ports              protocols for repositories and the unit of work
  → infrastructure/postgres            tenant-scoped transaction, repositories, audit + outbox
  → api/errors                         domain error → problem response
```

- **Services own the transaction.** The unit of work commits inside the service call, so a rule that fails at commit becomes a normal error response.
- **Database errors never reach a client.** `unit_of_work.translate` maps constraint violations to domain errors and uses only the primary message, because the detail line of a PostgreSQL error can contain row values.
- **Concurrent changes are detected.** Mutable rows carry `row_version`, maintained by a trigger. Updates name the version that was read; a stale update returns a conflict.
- **Every change is recorded twice in the same transaction:** an `audit_events` row (who, what, before and after) and an `outbox_events` row for later projection into indexes.

### Error responses

Errors use problem details (`application/problem+json`) with a stable `code`.

| Code | Status | Meaning |
|---|---|---|
| `unauthenticated` | 401 | No credentials, or an unknown or inactive identity |
| `permission_denied` | 403 | The caller's role does not allow the action |
| `not_found` | 404 | No such record in the caller's tenant and workspace |
| `conflict`, `invalid_transition` | 409 | Duplicate key, stale row, or a transition the lifecycle does not allow |
| `invalid_input`, `invariant_violation` | 422 | Malformed data, or a rule of the ontology would be broken |

### Roles

| Role | May do |
|---|---|
| `org_admin`, `workspace_owner` | Everything, including creating workspaces |
| `researcher` | Read; create projects; register papers, versions, parse runs and spans; create and correct claims |
| `reviewer` | Read; confirm or reject evidence; move claims through the review lifecycle |
| `viewer` | Read |
| `system_operator` | Nothing through the product API |

Roles are held per organization. Project-level overrides (`project_members`) and explicit grants (`access_policies`) are stored but not evaluated yet. The same person may hold a role that both writes and reviews (the administrator roles); a rule that the author of a claim cannot be its reviewer is not enforced and is an open policy question.

---

## 5. Changing the schema

Table definitions live in `backend/app/infrastructure/postgres/tables/` and are built with the helpers in `schema.py`:

- `define(name, scope, ...)` adds `id`, the ownership columns for the scope, `created_at`, `created_by`, and the unique constraints other tables reference.
- `ref(column, table)` adds a column, an index and a composite foreign key that includes the scope columns.
- `enum_column(name, Vocabulary)` adds a text column with a check constraint generated from a vocabulary in `app/domain/vocabulary.py`.

To add or change a table:

1. Edit the table definition. Add new status values to `vocabulary.py`.
2. Generate a migration: `uv run alembic revision --autogenerate -m "short description"`.
3. For a **new tenant-owned table**, add to the migration: `ENABLE ROW LEVEL SECURITY` and the `tenant_isolation` policy; a `touch_row` trigger if the table has `row_version`; `forbid_change` or `forbid_column_change` triggers if rows or columns must not change. Copy the statements from migration `0002`.
4. Follow expand-and-contract: add first, backfill, switch, remove in a later release.
5. Run the tests. These fail if a step was missed:
   - a tenant-owned table without row-level security;
   - a difference between the table definitions and the migrated schema;
   - a foreign key that does not include `tenant_id`;
   - a vocabulary that no column uses;
   - a column named like a probability of truth.

A migration must never import table definitions from the application: it would change meaning when the application changes. Migration `0002` keeps its own frozen lists for this reason.

---

## 6. Operating it locally

```bash
pnpm api:migrate
pnpm api:cli create-tenant --name "Example Lab" --slug example-lab \
    --admin-subject alice --admin-name "Alice Example"
pnpm api:cli add-user --tenant-id <id> --organization-id <id> \
    --subject rex --name "Rex Reviewer" --role reviewer
```

Both commands use the schema-owner connection. Requests are then signed with the header `X-Dev-Subject: alice`. Interactive API documentation is at `/api/docs` (use *Authorize* to set the header).

The shortest complete path through the API:

| Step | Request |
|---|---|
| Create a workspace | `POST /api/v1/workspaces` |
| Register a paper (idempotent on its identifiers) | `POST /api/v1/workspaces/{workspace}/papers` |
| Register a version (idempotent on the file's SHA-256) | `POST …/papers/{paper}/versions` |
| Record a parse run | `POST …/paper-versions/{version}/parse-runs` |
| Record an evidence span | `POST …/parse-runs/{parse_run}/spans` |
| Create a claim with evidence | `POST …/claims` |
| Confirm the evidence (reviewer) | `POST …/claims/{claim}/evidence/{link}/decision` |
| Accept the claim (reviewer) | `POST …/claims/{claim}/reviews` |
| Correct a claim (creates a new one) | `POST …/claims/{claim}/corrections` |

---

## 7. Tests that protect the platform

| Test file | What it proves |
|---|---|
| `tests/unit/domain/` | Text normalization, identifier forms, span locators, claim rules, the review lifecycle, role permissions |
| `tests/unit/test_schema_definitions.py` | Structural rules of every table, without a database |
| `tests/integration/test_schema_rules.py` | The database refuses to break isolation, immutability and each invariant, when attacked with plain SQL as the application role |
| `tests/integration/test_platform_flow.py` | The exit gate through the API: registration, idempotency, review, correction, roles, tenant isolation, audit and outbox |
| `tests/integration/test_cli.py` | Operator commands |

Integration tests give every test its own tenant and never clean up between tests: tenant isolation keeps them apart, which is itself a continuous check of that isolation.
