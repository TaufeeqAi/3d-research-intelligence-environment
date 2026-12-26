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

- **71 tables** covering every group in ontology §8: 69 created by migration `0002`, two added by `0004`.
- **Tenant isolation** by PostgreSQL row-level security on all 68 tenant-owned tables.
- **Invariants in the database**: immutability of evidence and history, the review lifecycle, and the cross-row rules I1, I3, I4, I5 and I8, enforced by constraints and triggers.
- **A working path with no model involved**: a publication can be registered, versioned, given a parse run, evidence spans and claims, and those claims can be reviewed and corrected, through the HTTP API.
- **An audit trail and a transactional outbox** written in the same transaction as every change.
- **Ingestion and extraction (M3)**: uploaded PDFs are stored, parsed in a sandbox, extracted, verified against the evidence policy and persisted as canonical records by a worker, with machine verification. See [Ingestion and extraction](ingestion.md); migration `0003` adds what it needs.
- **Retrieval and baseline question answering (M4)**: paper versions are chunked and indexed, and questions are answered with checked citations. See [Retrieval and baseline question answering](retrieval.md). Migration `0004` adds `document_chunks` (retrieval units, rebuildable from the parse output) and `research_run_citations` (the evidence bundle of an answer, immutable), and makes finished `retrieval_runs` and `research_runs` immutable.
- **Scientific knowledge graph (M5)**: relationships and citations are derived from ingested papers and projected into `kg_nodes` and `kg_edges`. See [Scientific knowledge graph](knowledge-graph.md). Migration `0005` adds `paper_version_id` and `derivation` to `relationships` (with a unique index on derived relationships), `label`, `resolution` and `derivation` to `paper_citations`, and the projection's structural edges: every edge names exactly one canonical source (a relationship, a citation, or the record it restates).

What is **not** built yet, and arrives with the milestone that needs it:

| Not yet built | Arrives with |
|---|---|
| Checking spans entered through the API against parse output when they are created. They are checked on request (`GET .../spans/{id}/resolution`, rules R1-R4); spans written by ingestion are checked before they are stored. | M4 |
| Services and endpoints for relationships, conflict assessments and hypotheses. Their tables and database rules exist and are tested. Experiments, results and entities are readable since M3. | M5, M7 |
| Handlers for outbox events (search index, graph projection). The worker delivers events in order and marks them processed. | M4, M5 |
| Deletion of a single paper. Projects, workspaces and tenants can be deleted since M11 ([Data lifecycle](data-lifecycle.md)). | — |

---

## 2. Where each rule is enforced

A rule is enforced at the lowest layer that can express it, and again above it where a clear error message helps the user. The database is the last line: its rules hold even if the application has a bug or is bypassed.

| Rule | Database | Domain and services |
|---|---|---|
| **I1** Accepted items taken from a paper have confirmed supporting evidence from the same paper version | Deferred constraint triggers on `claims`, `research_questions`, `results` and their evidence tables | `require_acceptable` before a review; rejecting the last support moves the claim to `disputed` |
| **I2** Evidence, assets, parse runs and history are immutable | `forbid_change` triggers (update and delete); finished extraction runs frozen. The one exception is the deletion of a whole project, workspace or tenant through `purge_rows` ([ADR-031](../adr/0031-governed-deletion-export-and-retention.md)) | No update methods exist |
| **I3** A version's `content_hash` never changes and equals its primary asset's hash | Column trigger; deferred check that the primary asset exists and matches | Version registration is idempotent on the hash |
| **I4** A relationship has the basis it claims | Check constraints; deferred trigger for the evidence basis | With the relationship services (M5) |
| **I5** No reference crosses tenants or workspaces | Composite foreign keys that include `tenant_id` and `workspace_id`; row-level security; typed-reference trigger | The tenant comes only from the authenticated principal |
| **I6** Extracted items name their extraction run | Check constraint | The ingestion pipeline sets the run on every item it stores |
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
4. The application role (`research_app`) does not own the tables and cannot bypass row-level security. The schema owner (`research_owner`) is exempt and is used only by migrations and operator commands. An API connected as the owner never becomes ready, and a worker does not start.
5. Composite foreign keys make cross-tenant references impossible even for the schema owner. For records of a workspace they include the workspace too.
6. The vector index and object storage have no row-level security. Their adapters add the scope to every call: a filter on tenant and workspace for searches, listings, writes and deletions, and a key prefix for objects (ADR-030).

These functions work across tenants. They run with the owner's rights and are granted by name, never to `PUBLIC`:

- `resolve_principal(issuer, subject)` finds the tenant an identity belongs to, whether the person and the tenant are active, and since when the person's sessions count (ADR-035);
- `resolve_api_token(lookup id)` finds the API token with this public id, with its hashes, the present role of its owner and the reason why it would be refused. The backend compares the hash and tells the reason only to somebody whose secret matched (ADR-035);
- `claim_ingestion_job` leases one job of any tenant and returns its identifiers only;
- `claim_outbox_events` leases events of any tenant and returns them **with their payload**, which can hold the text of a claim or an entity's name;
- `complete_outbox_event` and `fail_outbox_event` record how a delivery went, for the worker that leased the event (ADR-021, ADR-032);
- `extend_job_lease` and `release_worker_leases` renew or give back what the calling worker holds (ADR-032);
- `work_queue_statistics` returns totals of the queues by state and event type, without a tenant or an identifier (ADR-033);
- the functions of deletion are described in [Data lifecycle](data-lifecycle.md) §3 (ADR-031).

`end_user_sessions(person)` also runs with the owner's rights, but only for the tenant of the transaction: the application cannot change people, and this lets it end the sessions of one now. The time cannot be chosen and never moves back (ADR-035).

The work itself then runs in a unit of work scoped to that tenant. The API and the workers share one role today, so the API could call the worker's functions too; ADR-030 describes the separation.

Trigger functions that check invariants run with the owner's rights, so row-level security cannot hide the rows they need. They only raise an error or stay silent, and say the same for a record of another tenant as for one that does not exist.

**Rights of a runtime role.** Migrations grant them to the roles that already exist. A role created later needs exactly these:

| Object | Rights |
|---|---|
| Tables with a tenant | `SELECT`, `INSERT`, `UPDATE`, `DELETE`, limited by the policy |
| `tenants`, `organizations`, `users`, `memberships`, `alembic_version` | `SELECT` |
| `model_registry`, `prompt_registry`, `schema_registry` | `SELECT`, `INSERT` |
| `api_tokens`, `api_token_settings` | `SELECT`, `INSERT`, `UPDATE`, limited by the policy; no `DELETE` |
| `resolve_principal`, `resolve_api_token`, `end_user_sessions`, `claim_ingestion_job`, `claim_outbox_events`, `complete_outbox_event`, `fail_outbox_event`, `extend_job_lease`, `release_worker_leases`, `work_queue_statistics` | `EXECUTE` |
| `deletion_requests`, `data_exports` and the functions of deletion | See [Data lifecycle](data-lifecycle.md) §3 |

`tests/integration/isolation/test_database_role.py` compares these with the database, so a table or function that a migration adds must be declared there.

**Consequences to remember.** Tenants, organizations, people and memberships cannot be changed by the application: use the operator commands (§6). Background workers use the application role too: they reach other tenants only through the functions above, never by reading tables directly.

---

## 4. How a request is handled

```text
HTTP request
  → api/dependencies.get_principal     who is calling (OIDC bearer token, API token, or the development header)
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
| `session_ended` | 401 | The session was ended on the server, for example by "sign out everywhere". Renewing the token does not help: sign in again |
| `permission_denied` | 403 | The caller's role, or the scopes of their API token, do not allow the action |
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

### Sign-in modes

`RESEARCH_AUTH_MODE` chooses how the caller is identified (ADR-029). Both end in the same place: `resolve_principal(issuer, subject)` finds the registered, active user, and everything after that (tenant, roles, row-level security) is identical.

| Mode | Credential | Issuer used for the lookup | Where |
|---|---|---|---|
| `dev` (default) | Header `X-Dev-Subject: <subject>` | `dev` | Local work, tests and CI only; refused in staging and production |
| `oidc` | Header `Authorization: Bearer <access token>` | The token's `iss`, which must be `RESEARCH_OIDC_ISSUER` | Every shared deployment |

In both modes a program can send an API token, `Authorization: Bearer riat_...` ([API tokens](../development/api-tokens.md), ADR-035). It is recognised by its prefix and never tried as an access token of the provider, or the other way round. It leads to the same principal as its owner, with what its scopes leave of their role.

In `oidc` mode the API checks each token itself (`infrastructure/identity/oidc.py`, behind the `AccessTokenVerifier` port): signature by a key the provider publishes (asymmetric algorithms only), issuer, audience `RESEARCH_OIDC_AUDIENCE`, expiry, not-before and issue time within `RESEARCH_OIDC_CLOCK_SKEW_SECONDS`, and a subject. Keys are found through the provider's discovery document, cached for ten minutes and fetched again when a token names an unknown key, at most every 30 seconds. A refused token gets `401` with `WWW-Authenticate: Bearer ... error="invalid_token"`; an unreachable provider with no cached keys gets `503`, so clients do not sign people out during an outage. Tokens are never logged. Register people with `--issuer <issuer>` and their `sub` claim as the subject; an email address never identifies anyone. `GET /api/v1/meta` tells clients which mode is active and, for `oidc`, the provider and public client ids.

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
| `tests/integration/isolation/` | Nothing crosses a tenant, organization or workspace: every route with every identifier and role, every table and function as the application role, and forged events and jobs. New routes and tables fail until they are declared (`declared.py`, `test_database_role.py`) |
| `tests/unit/test_vector_index_isolation.py`, `tests/unit/test_object_storage_isolation.py` | Every method of the index and of object storage, attacked with foreign identifiers and hostile keys |
| `tests/integration/test_cli.py` | Operator commands |

Integration tests give every test its own tenant and never clean up between tests: tenant isolation keeps them apart, which is itself a continuous check of that isolation.
