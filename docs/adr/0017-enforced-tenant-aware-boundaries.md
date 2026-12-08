# ADR-017: Enforced tenant-aware boundaries in every data path

| Field | Value |
|---|---|
| ID | ADR-017 |
| Title | Enforced tenant-aware boundaries in every data path |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M2 Canonical data platform (model), M11 (full hardening) |

## Context

Research groups store unpublished questions, hypotheses, experiment plans and uploaded documents. Leakage between tenants is a critical risk. Tenant data lives in PostgreSQL, Qdrant, object storage, the graph projection, GraphRAG artifacts, workflow checkpoints, Redis and telemetry. A common failure is that workspace IDs exist in the frontend but are not enforced in every storage and worker path.

## Problem

How is tenant isolation designed so that it holds in every path, including background workers?

## Decision

- **Shared infrastructure with enforced isolation** is the default. Every tenant-owned record carries `tenant_id`, and workspace- or project-scoped records also carry `workspace_id` / `project_id` (ontology §2).
- **Tenant identity comes only from authenticated context** (OIDC session or service identity). Client-supplied tenant, workspace or project IDs are treated as requests, then authorized; never as proof of access.
- **Every repository and adapter enforces tenant scope**: PostgreSQL repositories, Qdrant searches (mandatory backend-added filters), object storage (tenant-prefixed keys, access only through the backend or short-lived signed URLs), graph queries, GraphRAG artifacts, checkpoints and caches (tenant-prefixed Redis keys).
- **PostgreSQL row-level security** is enabled on tenant-owned tables as defence in depth. The application sets the tenant context per transaction; runtime roles cannot bypass RLS; migration and admin roles are separate and not used by the application.
- **Workers re-derive tenant context** from the canonical job or run record, not from the message payload alone.
- **No foreign key crosses tenants** (I5), enforced by composite keys or triggers.
- **Strict isolation option:** dedicated Qdrant collections or shards, separate buckets, or dedicated databases can be offered per tenant when a customer requires it, behind the same ports.
- Requirements and test obligations are detailed in [Security and Data Governance](../security/security-and-data-governance.md).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Database (or schema) per tenant | Strongest isolation, but costly migrations, connection management and operations at many small tenants. Offered later as the strict-isolation option. |
| Application-level filtering only | A single missed filter leaks data; RLS provides a second, independent check. |
| Collection per tenant in Qdrant by default | Many small collections are harder to operate; reserved for strict isolation. |

## Consequences

**Positive**

- Two independent isolation layers in the canonical store; uniform rules for all other stores.

**Negative / costs**

- Every query and adapter carries tenant context; RLS adds configuration and testing work.
- Cross-tenant features (for example, sharing public-paper extractions, ontology OQ-1) require a separate ADR and legal review.

## Security implications

This ADR is the core isolation control. Negative tests must exist for every data path; RLS bypass cases are tested with the real application role. Audit events record administrative and cross-workspace access.

## Operational implications

Support and operator access to tenant data uses a separate, audited system-operator role. Backups preserve `tenant_id` so per-tenant export and deletion are possible.

## Migration implications

Designed in from M2, so no retrofit is needed. Moving a tenant to dedicated infrastructure is an export and import using the same schema.

## Validation criteria

- [ ] A cross-tenant test suite covers PostgreSQL repositories, raw SQL under the application role, Qdrant search, object storage access, graph traversal, GraphRAG artifacts, checkpoints and caches; 100% pass is a release gate.
- [ ] A test with a forged workspace or tenant ID in a request is rejected.
- [ ] A worker test with a tampered job payload cannot act on another tenant's records.
- [ ] Successful unauthorized tenant access in production: 0 (monitored through audit anomaly checks).

## Reconsider when

Customer requirements demand dedicated infrastructure, or regulation requires physical separation.

## Related documents

- [Security and Data Governance](../security/security-and-data-governance.md)
- [Scientific Ontology](../research/scientific-ontology.md) §2, §6 (I5)
- ADR-006, ADR-007, ADR-012
