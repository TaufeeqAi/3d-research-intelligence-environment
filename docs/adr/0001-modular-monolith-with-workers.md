# ADR-001: Modular monolith with independently scalable workers

| Field | Value |
|---|---|
| ID | ADR-001 |
| Title | Modular monolith with independently scalable workers |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M1 Engineering foundation |

## Context

The system has several domains (identity and workspaces, publications, evidence and claims, entities and graph projection, retrieval, research workflows, hypotheses, evaluation, audit). Their data is tightly linked: a claim references a paper version, evidence spans, entities and conditions, and almost every operation must enforce the same tenant scope and provenance invariants (see the [Scientific Ontology](../research/scientific-ontology.md) §6). The workload has two very different shapes: short interactive API requests, and long CPU- and LLM-bound background work (parsing, extraction, indexing, evaluation). The team is small.

## Problem

How should the backend be split into deployable units?

## Decision

- The backend is **one codebase and one deployable application image** organized into domain modules with explicit public interfaces (see ADR-005).
- It runs as **several process types** from that image: the FastAPI API process, an ingestion worker, a research worker, an evaluation worker and a maintenance worker (outbox consumer, reconciliation, reindex).
- Each process type scales independently (separate replica counts and resource limits).
- Modules communicate in-process through application-service interfaces, never by reading each other's tables directly.
- Canonical writes go through one PostgreSQL database (ADR-006). Cross-module side effects that leave the transaction go through the outbox (ADR-018).
- Microservices, a service mesh and Kubernetes are **not** introduced until an ADR cites workload or operational evidence.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Microservices per domain | Distributed transactions across claims, evidence and entities; many more deployables to secure and operate; no measured need. Would win if teams or modules need independent release cadence or have proven resource contention. |
| Single process (API does all work) | Long parses and LLM calls would block request handling and could not be scaled separately. |
| Serverless functions per pipeline step | Execution-time limits, cold starts and harder local reproduction of long ingestion runs. |

## Consequences

**Positive**

- One transaction boundary for canonical records; invariants are enforced in one place.
- Simple local development (Docker Compose) and simple deployment.
- Background load cannot starve the API, because workers run in separate processes.

**Negative / costs**

- Module boundaries depend on discipline and automated import rules, not network boundaries.
- All process types share a dependency set, so the image is larger than any single process needs.

## Security implications

Fewer network surfaces. Each process type gets its own runtime database role and credentials scoped to what it needs (for example, the evaluation worker cannot write canonical claims). Tenant context must still be carried explicitly into every worker job (ADR-017).

## Operational implications

One image to build, scan and version. Dashboards and alerts are split per process type (queue age, saturation, error rates). Worker pools are sized separately.

## Migration implications

If a module must later become a separate service, its application-service interface becomes the service API and its outbox events become the integration contract. Because modules do not share tables, extraction is a bounded change.

## Validation criteria

- [ ] CI import-linter rules fail a build when one module imports another module's internals or tables (checked from M1).
- [ ] API p95 acknowledgement latency stays within its SLO while an ingestion batch of the benchmark corpus is running (load test in M12).
- [ ] Each process type can be scaled to zero and back without data loss (recovery test).

## Reconsider when

Measured contention between modules cannot be fixed by worker scaling, or two parts of the system need independent release cycles owned by different teams.

## Related documents

- [Architecture Charter](../architecture/architecture-charter.md)
- ADR-005, ADR-006, ADR-017, ADR-018
