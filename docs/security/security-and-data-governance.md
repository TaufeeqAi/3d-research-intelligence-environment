# Security Requirements and Data Governance

| Field | Value |
|---|---|
| Document | Security Requirements and Data Governance |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Security architecture |
| Status | Proposed |
| Related | [Architecture Charter](../architecture/architecture-charter.md), [Scientific Ontology](../research/scientific-ontology.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md), ADR-017, ADR-020 |

Security and tenant isolation shape the data design from the first migration. This document lists the requirements every milestone must respect. Formal hardening and adversarial testing are scheduled in milestone M11, but nothing in M1–M10 may be built in a way that makes these requirements harder to meet.

---

## 1. Data classification

| Class | Examples | Handling |
|---|---|---|
| **C1 Public bibliographic** | Titles, authors, venues, identifiers | May be cached and shared; source recorded |
| **C2 Document content** | PDFs, parse outputs, evidence spans, extracted items | Tenant-private; stored and processed under recorded rights; never in general telemetry |
| **C3 User-generated research** | Questions, answers, notes, hypotheses, reviews, conflict assessments | Tenant-private; project-scoped access |
| **C4 Account and identity** | User profiles, memberships, emails | Tenant-private; minimized; protected per privacy law |
| **C5 Operational** | Metrics, traces, logs | Redacted; no C2 or C3 content by default |
| **C6 Secrets** | API keys, database credentials, signing keys | Secret manager only; never in code, logs or client bundles |

What a tenant imports is itself C3: the list of papers a group is reading is confidential.

---

## 2. Identity and access

| ID | Requirement |
|---|---|
| SEC-ID-1 | Authentication through OIDC (authorization code flow with PKCE for browser and desktop clients). |
| SEC-ID-2 | Role-based access with organization, workspace and project scope. Roles: `org_admin`, `workspace_owner`, `researcher`, `reviewer`, `viewer`, `system_operator`. |
| SEC-ID-3 | `system_operator` can operate the platform but cannot read tenant content without a recorded, time-limited access grant. |
| SEC-ID-4 | API tokens are scoped, expire, can be revoked and are rotated. |
| SEC-ID-5 | Sessions have idle and absolute timeouts; sign-out revokes server-side sessions. |
| SEC-ID-6 | Sensitive operations write audit events: role changes, sharing, exports, deletions, review decisions, entity merges, operator access. |

**Status (M11).** Tests named here are in `backend/tests/integration/isolation/` unless a path is given; the [threat model](threat-model.md) lists the rest.

- **SEC-ID-1: met.** In `oidc` mode (ADR-029) the API verifies bearer access tokens against the provider's published keys, with asymmetric algorithms only, and checks issuer, audience, expiry, not-before and subject. ID, refresh and logout tokens are refused even when they name the API's audience (ADR-030). The web and desktop clients use the authorization code flow with PKCE, the desktop through the system browser with a loopback redirect. The development header is refused outside local, test and CI environments. Status and roles are read from the database for every request, so a suspended person or tenant is refused at once, whatever the token says.
- **SEC-ID-2: met for organizations and workspaces.** A role is held per organization and applies to its workspaces and projects. `test_every_route.py` tries every role on every route, and refuses to pass for a route that declares no expectation. Overrides per project (`project_members`) and explicit grants (`access_policies`) are stored but not evaluated, and administrators may review their own work; both are decisions for the owner (threat model §10).
- **SEC-ID-3: partly met.** `system_operator` reads no tenant content, not even the names of workspaces. Recorded, time-limited access grants do not exist, so there is no way to give an operator access through the product.
- **SEC-ID-4: met.** A person makes API tokens for their programs ([ADR-035](../adr/0035-api-tokens-for-programs-and-ending-sessions.md), [guide](../development/api-tokens.md)). A token has one or more of four scopes, for one organization or one workspace, and may do at most what the present role of its owner allows; `test_every_route_with_a_token.py` tries every role with every scope on every route. It always has an end (90 days at most by default), can be rotated with a chosen overlap, and is refused with the next request after it was revoked. Administrators see and revoke the tokens of their organization and can turn them off. Only a hash is stored. No token can manage access, provider keys or models, review, export or delete. The use of a dead token is audited.
- **SEC-ID-5: met, together with the provider.** Idle and absolute session limits are realm settings (the development realm uses 30 minutes and 10 hours for browser sessions, 5-minute access tokens, rotating refresh tokens), and sign-out revokes the refresh token at the provider. On this server a person can sign out everywhere, and an administrator or an operator can end somebody's sessions: tokens of a session that began earlier are refused from the next request on, also renewed ones (ADR-035). An ordinary sign-out ends one session at the provider, and its access token still works until it expires, 5 minutes in the development realm. The limits depend on the provider's settings, and recognising a renewed session needs a provider that sends `auth_time`, as Keycloak does.
- **SEC-ID-6: met for what the product does.** Review decisions, entity merges, provider keys and model choices, and the operator's registration of tenants and people are audited. Changes of roles, sharing and operator access do not exist as product functions yet.

---

## 3. Tenant isolation

| ID | Requirement |
|---|---|
| SEC-TI-1 | Tenant, workspace and project identity are derived from the authenticated session on the backend. A client-supplied identifier is only a selector and is always checked against the session's memberships. |
| SEC-TI-2 | Every repository and adapter (PostgreSQL, vector index, object storage, cache, workflow checkpointer, graph projection) applies tenant scope. There is no unscoped query path in application code. |
| SEC-TI-3 | PostgreSQL row-level security is enabled on all tenant-owned tables as a second line of defence. The application connects with a role that cannot bypass it. Migrations run with a separate role. |
| SEC-TI-4 | Cross-tenant references are impossible by construction (Ontology I5). |
| SEC-TI-5 | Vector search filters on tenant and workspace are added by the backend, never taken from the client. |
| SEC-TI-6 | Object-storage keys are namespaced by tenant, and downloads use short-lived signed URLs issued after an authorization check. |
| SEC-TI-7 | Caches and workflow checkpoints include tenant scope in their keys. |
| SEC-TI-8 | A negative test exists for every data path: a user of tenant B attempts to read, list, search, export and stream tenant A's data, and fails. |
| SEC-TI-9 | Dedicated collections, schemas or databases per tenant are supported as an option for customers who require them, without changing domain code. |

**Status (M11).** Tests named here are in `backend/tests/integration/isolation/` unless a path is given.

- **SEC-TI-1: met.** The tenant comes from the resolved identity. A workspace is opened only for somebody with a role in its organization, and every other identifier is looked up inside that workspace. An identifier of somebody else gets the same answer as one that does not exist, between tenants, between organizations of one tenant and between workspaces (`test_every_route.py`).
- **SEC-TI-2: met for PostgreSQL, the vector index, object storage and the graph projection**, which is stored in PostgreSQL. The database functions that lease work across tenants are the declared exception; the work itself runs inside one tenant, and forged events and jobs reach nothing of another workspace (`test_forged_work.py`). There is no shared cache and no workflow checkpointer yet.
- **SEC-TI-3: met.** Every table with a tenant has row-level security. The runtime role owns nothing, cannot change who exists or rewrite the shared registries, and can call only the functions granted to it by name (ADR-030, migration 0011). The API does not become ready and the worker does not start with a role that is exempt from the policies (`test_database_role.py`).
- **SEC-TI-4: met.** Composite foreign keys hold tenant and, for the records of a workspace, workspace (`backend/tests/integration/test_schema_rules.py`).
- **SEC-TI-5: met.** The adapter adds both to every search, listing, write and deletion (`backend/tests/unit/test_vector_index_isolation.py`).
- **SEC-TI-6: met in part.** Keys start with the tenant and workspace, and a store opened for one tenant refuses every other key (`backend/tests/unit/test_object_storage_isolation.py`). Files are delivered by the API after its permission check; signed addresses are not used.
- **SEC-TI-7: nothing to apply it to yet.** The caches in the process hold provider clients and model lists by credential and version, and the provider's public keys.
- **SEC-TI-8: met for every route and adapter that exists.** Reading, listing, searching, downloading, streaming and writing are attacked. A new route, table, database function, index method or storage method fails a test until it is declared and covered. Export by the server does not exist yet.
- **SEC-TI-9: open.** One deployment per customer is possible today; a dedicated collection, schema or database per tenant inside a deployment is not.

---

## 4. Untrusted content

Every uploaded or imported document is untrusted. It may contain malformed structures, embedded scripts or text written to manipulate an LLM.

| ID | Requirement |
|---|---|
| SEC-UC-1 | Files are validated before processing: type by content (not extension), size and page limits, checksum. |
| SEC-UC-2 | Parsing runs in an isolated sandbox with no network access, a read-only filesystem except a scratch directory, and CPU, memory and time limits. |
| SEC-UC-3 | Document text is passed to LLMs only as clearly delimited data, never as instructions. System prompts state that document content cannot change the task. |
| SEC-UC-4 | Extraction and research steps that read documents have no tools with side effects (no writes outside their output schema, no network, no code execution). |
| SEC-UC-5 | LLM outputs are validated against a strict schema; anything outside it is rejected, not repaired by guessing. |
| SEC-UC-6 | A test set of crafted PDFs (prompt injections, oversized objects, malformed tables, hidden text) runs in CI once ingestion exists. |
| SEC-UC-7 | The web client renders extracted text as text, never as HTML. |

**Status of SEC-UC-1 to SEC-UC-7 (M11).** How each is met, how it is tested and what it does not stop is in [Untrusted content](untrusted-content.md).

| ID | Status |
|---|---|
| SEC-UC-1 | Met |
| SEC-UC-2 | Met on Linux, where the kernel enforces it and the worker refuses to start without it in staging and production. On Windows and macOS only a Python audit hook restricts files and network (ADR-036) |
| SEC-UC-3 | Met. Document text is escaped in every prompt, so it cannot leave its element. This does not keep a model from following it |
| SEC-UC-4 | Met. No request offers a tool, and a task that declares one cannot be built |
| SEC-UC-5 | Met |
| SEC-UC-6 | Met. The set is code in the backend's test suite and runs with every change. Text that a reader cannot see is left out and reported |
| SEC-UC-7 | Met, also for exported files |

---

## 5. AI-specific threats

| Threat | Requirement |
|---|---|
| Prompt injection in documents | SEC-UC-3, SEC-UC-4, SEC-UC-6 |
| Hallucinated citations | Evidence Policy §4 and §7: every citation resolves and is validated before an answer is returned |
| False graph relationships | Ontology I4: every edge has evidence, an inference rule or a human reviewer |
| Agent runaway | Every workflow has step limits, timeouts and token and cost budgets; exceeding one ends the run cleanly and records why. Token budgets cover every model call (M11) |
| Unauthorized tool execution | Each workflow has an explicit tool allowlist; ingestion, research and administration capabilities are separate |
| Cross-tenant retrieval | SEC-TI-2, SEC-TI-5, SEC-TI-8 |
| Provider data exposure | §7 below |
| Telemetry leakage | §8 below |

---

## 6. Data protection

| ID | Requirement |
|---|---|
| SEC-DP-1 | TLS for all traffic, including internal service traffic where it crosses hosts. |
| SEC-DP-2 | Encryption at rest for the database, object storage, backups and vector index storage. |
| SEC-DP-3 | Secrets live in a secret manager; local development uses a `.env` file that is never committed. |
| SEC-DP-4 | Backups are encrypted, tested by a restore drill on a schedule, and kept for a defined period. Implemented by ADR-032: sets of the database and the stored files, encrypted with age for public keys, so the host that makes them cannot read them; the newest set of 7 days, 4 weeks and 6 months is kept, and the newest verified set always; a weekly drill in CI loses everything and restores it. The backup key and the credentials master key are kept apart from the sets ([runbook](../operations/backup-and-restore.md)). |
| SEC-DP-5 | Project and workspace export produces the tenant's data in an open format: JSON Lines, a manifest with checksums, and the original files. Only people who may export can create or download one; it holds no secrets and nothing of another tenant or project, expires, and is audited ([ADR-031](../adr/0031-governed-deletion-export-and-retention.md), [Data lifecycle](../architecture/data-lifecycle.md) §4). |
| SEC-DP-6 | Deletion removes a project's, workspace's or tenant's canonical records, files, vector entries, graph projections, caches and checkpoints, and records a deletion audit event with counts and identifiers only. A project's papers belong to its workspace and stay. Evidence is deleted through one recorded, audited database path, after a grace period (seven days by default). Backups age out on their schedule; after a restore, `reapply-deletions` deletes again what the backup brought back ([ADR-031](../adr/0031-governed-deletion-export-and-retention.md), [Data lifecycle](../architecture/data-lifecycle.md)). |

---

## 7. LLM and external provider governance

| ID | Requirement |
|---|---|
| SEC-PR-1 | A provider is used only after review of its data terms: no training on customer data, documented retention, data region and sub-processors. |
| SEC-PR-2 | Providers are accessed through an internal interface so they can be replaced; the provider, model and version are recorded on every run. |
| SEC-PR-3 | Calls carry only the minimum content needed for the task. |
| SEC-PR-4 | Per-run token and cost caps are enforced in code. |
| SEC-PR-5 | External scholarly APIs are used within their terms and rate limits, and never receive tenant content beyond the identifiers needed for lookup. |
| SEC-PR-6 | Provider keys that organizations store are sealed with envelope encryption under a master key kept outside the database, bound to their row, checked with the provider before they are stored, managed only by organization administrators, and never returned, logged, queued or traced (ADR-027). |
| SEC-PR-7 | A model endpoint that a person types is called over https and must not resolve to a private, loopback or link-local address on hosted deployments (ADR-027). |

**Status of SEC-PR-3 and SEC-PR-4 (M11).** SEC-PR-3 is met: a call carries the text of one paper, or the passages and labels its task needs, and nothing about users or tenants. SEC-PR-4 is met for tokens: one budget covers all calls for a paper, an answer, a search for counter-evidence or a build of theme reports, and a provider that does not report its use is charged an estimate. Costs are recorded and not capped in money, and there is no budget per organization and day.

**Status of SEC-PR-7 (M11): met.** The address is checked when each connection is opened, and the connection goes to the address that was checked, so a name that changes its answer later is refused. Shared, mapped, translated and cloud metadata addresses are refused too, redirects are not followed, and a stored key is sent only to the address it was stored for (ADR-030, `backend/tests/unit/test_model_endpoint_egress.py`).

---

## 8. Observability data

| ID | Requirement |
|---|---|
| SEC-OB-1 | Telemetry does not contain paper text, prompts, model outputs, question text or personal data by default. |
| SEC-OB-2 | Identifiers that are needed for debugging (tenant, run, paper) go into traces and logs, not metric labels, and those stores are access-controlled. |
| SEC-OB-3 | Debug capture of prompts or outputs is opt-in per environment, time-limited, redacted and access-controlled. |
| SEC-OB-4 | Telemetry retention periods are defined and enforced. |

**Status (M11).** SEC-OB-1 is enforced in the API, the workers and the command line, at the last step before a record is printed or exported: log fields, span attributes and metric label values pass only if they are on an allowlist, exceptions lose their messages, and messages of libraries lose their values. A test puts a marker word into papers, searches, questions, hypotheses, provider replies and errors, and finds it nowhere in the telemetry. SEC-OB-2 is met in the repository's monitoring stack: identifiers are in traces and logs only, metric labels are closed sets, the stores are not published, and Grafana asks for a login. Personal access with roles through the identity provider has to be set up for a hosted deployment. SEC-OB-3: there is no debug capture, and none can be switched on (ADR-033). SEC-OB-4: traces are kept for 7 days, logs for 14 and metrics for 31; the periods are set in the configuration and pinned by a test. That old data is deleted when a period ends was not observed. The web and desktop apps send no telemetry. See [Observability](../operations/observability.md).

---

## 9. Scientific data governance

| ID | Requirement |
|---|---|
| GOV-1 | Paper versions, corrections and retraction status are recorded and shown (Evidence Policy §9). |
| GOV-2 | Author claims, measured results, author interpretations, system inferences and human assertions are distinguished (Ontology §5.1). |
| GOV-3 | Model, prompt, parser and schema lineage is kept for every extracted item. |
| GOV-4 | License and access basis are recorded for every paper; redistribution is never assumed (Evidence Policy §11). |
| GOV-5 | Customer data is not used to train or fine-tune models. Any future use requires explicit, documented opt-in. |
| GOV-6 | Benchmark annotations, if published, contain identifiers, locators, short quotations and labels only. |

---

## 10. Supply chain and platform

| ID | Requirement |
|---|---|
| SEC-SC-1 | Dependencies are pinned in lockfiles (pnpm, uv, Cargo). |
| SEC-SC-2 | Dependency and container vulnerability scanning runs in CI. |
| SEC-SC-3 | A software bill of materials is produced for each release. |
| SEC-SC-4 | Desktop releases are signed, and the updater verifies signatures. |
| SEC-SC-5 | Desktop native permissions are the minimum needed, each with a documented use case (ADR-019). |
| SEC-SC-6 | Branch protection and code review are required for the main branch. |

**Status (M11).** SEC-SC-2: every CI run audits the JavaScript, Python and Rust dependencies (JavaScript build and test tools fail for critical findings only, everything that ships for moderate ones too), lists the packages of the API image and fails on a high or critical vulnerability in it that has a fix; the full list is kept with the run. Exceptions live in `.github/grype.yaml` and `apps/desktop/src-tauri/deny.toml`, each with its reason and a date to look again. SEC-SC-3: the API image's bill of materials is kept with every CI run, and the desktop app's is attached to its release, both in CycloneDX format. Workflow actions, scanner images and the API's base images are pinned to exact commits or digests, because a tag can be moved to other code; Dependabot proposes the updates. Still open: SEC-SC-6, a repository setting that the owner has to turn on.

---

## 11. Security testing plan

| Test | Starts | Gate |
|---|---|---|
| Row-level security and cross-tenant negative tests on the database | M2 | Every tenant-owned table covered |
| Cross-tenant tests for vector index, object storage, cache and checkpoints | M3–M4 | Every adapter covered |
| Malicious-file and prompt-injection test set | M3; complete since M11 | Runs in CI on every change ([Untrusted content](untrusted-content.md) §6) |
| Tool allowlist and budget tests for workflows | M4; complete since M11 | Every workflow covered; a model call without them fails a test |
| Dependency and container scanning | M1 | No unreviewed critical findings at release |
| Threat model review | M0 draft, M11 full review | Reviewed and signed off before the enterprise release candidate |
| Backup restore drill (`restore-drill.yml`, weekly; with a real set each quarter, see the [drill log](../operations/backup-and-restore.md#7-drill-log)) | M11 | Demonstrated in the last 30 days before each release |

---

## 12. Open questions

| ID | Question | Proposed default |
|---|---|---|
| SQ-1 | Which OIDC provider: managed service or self-hosted? | Managed provider for early releases; any provider with discovery, published keys, PKCE and loopback redirects works (ADR-029). Keycloak is used for local work |
| SQ-2 | Data regions required by early customers? | Single region until a customer requires otherwise |
| SQ-3 | Retention period for deleted-data backups and telemetry | To be set with legal review. `apply-retention` enforces engineering defaults until then: audit events 730 days, delivered outbox events and records of old exports 30 days, export files 72 hours ([Data lifecycle](../architecture/data-lifecycle.md) §5). Backups and telemetry are kept by their own systems |
| SQ-4 | Which privacy regimes apply (e.g. GDPR for EU users)? | Assume GDPR applies; confirm with legal review |

---

## 13. Requests and responses

| ID | Requirement |
|---|---|
| SEC-RQ-1 | Requests are limited per person and per tenant by what they cost, and per network address without a valid sign-in. Every operation belongs to a cost class. The limits hold across all API processes, survive the loss of the shared store, and store no token, name or address. |
| SEC-RQ-2 | The address of a client is taken from a header only when a proxy that the deployment names wrote it. |
| SEC-RQ-3 | The size of a request and the time it may take are limited while it arrives, whatever it announces. A caller is identified before the body is read. A refused or broken upload leaves no file behind. |
| SEC-RQ-4 | Work that runs long is limited by how much of it runs at once, until it has really ended. Limits do not cut an answer that has started. |
| SEC-RQ-5 | Every answer, also errors and streams, carries headers that stop it from being framed, guessed at, cached or embedded by another site. Stored files are delivered so that nothing in them runs. |
| SEC-RQ-6 | A deployed server answers only to its own names, does not publish its description, and does not name its software. |
| SEC-RQ-7 | A page of an origin that is not listed gets no answer it could read, and its requests are refused. |
| SEC-RQ-8 | The web app is delivered with a content security policy without inline scripts, by a server without privileges. |
| SEC-RQ-9 | The clients tell people how long to wait, wait themselves, and do not repeat a refused request early. |

**Status (M11).** All nine are met in the code, each with tests that fail without it; numbers, reasons and residual risks are in [ADR-034](../adr/0034-request-limits-and-web-protection.md). Staging and production do not start without Redis, a secret for hashing addresses, and the names of the server. The built web app was checked in a real browser: the PDF reader and the 3D map work, and the policy stopped nothing. SEC-RQ-2 needs the right proxies in the settings. TLS, limits per connection and protection against floods that fill the network are not part of the product; [Edge security](../operations/edge-security.md) says what a deployment has to provide.
