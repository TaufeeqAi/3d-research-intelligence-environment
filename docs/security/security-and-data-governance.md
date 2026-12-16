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

**Status (M10).** SEC-ID-1 is met by the API's `oidc` mode (ADR-029): bearer access tokens are verified against the provider's published keys with asymmetric algorithms only, and issuer, audience, expiry, not-before and subject are checked; the web and desktop clients use the authorization code flow with PKCE, the desktop through the system browser with a loopback redirect. The development header is refused outside local, test and CI environments. SEC-ID-5 is delegated to the provider: idle and absolute session limits are realm settings (the development realm uses 30 minutes and 10 hours for browser sessions, 5-minute access tokens, rotating refresh tokens), and sign-out revokes the refresh token at the provider. Still open: SEC-ID-4 (API tokens for programs), server-side revocation checks of access tokens before they expire (they live five minutes), and the M11 review of the desktop threat model.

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

---

## 5. AI-specific threats

| Threat | Requirement |
|---|---|
| Prompt injection in documents | SEC-UC-3, SEC-UC-4, SEC-UC-6 |
| Hallucinated citations | Evidence Policy §4 and §7: every citation resolves and is validated before an answer is returned |
| False graph relationships | Ontology I4: every edge has evidence, an inference rule or a human reviewer |
| Agent runaway | Every workflow has step limits, timeouts and token and cost budgets; exceeding one ends the run cleanly and records why |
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
| SEC-DP-4 | Backups are encrypted, tested by a restore drill on a schedule, and kept for a defined period. |
| SEC-DP-5 | Project export produces the tenant's data in an open format (JSON plus original files). |
| SEC-DP-6 | Deletion removes a project's or tenant's canonical records, files, vector entries, graph projections, caches and checkpoints, and records a deletion audit event. Backups age out on their schedule. |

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

---

## 8. Observability data

| ID | Requirement |
|---|---|
| SEC-OB-1 | Telemetry does not contain paper text, prompts, model outputs, question text or personal data by default. |
| SEC-OB-2 | Identifiers that are needed for debugging (tenant, run, paper) go into traces and logs, not metric labels, and those stores are access-controlled. |
| SEC-OB-3 | Debug capture of prompts or outputs is opt-in per environment, time-limited, redacted and access-controlled. |
| SEC-OB-4 | Telemetry retention periods are defined and enforced. |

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

---

## 11. Security testing plan

| Test | Starts | Gate |
|---|---|---|
| Row-level security and cross-tenant negative tests on the database | M2 | Every tenant-owned table covered |
| Cross-tenant tests for vector index, object storage, cache and checkpoints | M3–M4 | Every adapter covered |
| Malicious-file and prompt-injection test set | M3 | Runs in CI on ingestion changes |
| Tool allowlist and budget tests for workflows | M4 | Every workflow covered |
| Dependency and container scanning | M1 | No unreviewed critical findings at release |
| Threat model review | M0 draft, M11 full review | Reviewed and signed off before the enterprise release candidate |
| Backup restore drill | M11 | Demonstrated in the last 30 days before each release |

---

## 12. Open questions

| ID | Question | Proposed default |
|---|---|---|
| SQ-1 | Which OIDC provider: managed service or self-hosted? | Managed provider for early releases; any provider with discovery, published keys, PKCE and loopback redirects works (ADR-029). Keycloak is used for local work |
| SQ-2 | Data regions required by early customers? | Single region until a customer requires otherwise |
| SQ-3 | Retention period for deleted-data backups and telemetry | To be set with legal review |
| SQ-4 | Which privacy regimes apply (e.g. GDPR for EU users)? | Assume GDPR applies; confirm with legal review |
