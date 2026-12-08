# ADR-006: PostgreSQL as the canonical scientific database

| Field | Value |
|---|---|
| ID | ADR-006 |
| Title | PostgreSQL as the canonical scientific database |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M2 Canonical data platform |

## Context

The architectural thesis is that the canonical scientific evidence model is the source of truth, and every index, graph, summary and visualization is derived from it. The [Scientific Ontology](../research/scientific-ontology.md) defines highly relational records (paper → version → asset → parse run → span → claim evidence) with invariants I1–I14 that must be enforced as close to the data as possible, plus strict tenant isolation.

## Problem

Which store holds canonical scientific records and transactional state?

## Decision

- **PostgreSQL** (a currently supported major version, pinned in M1) holds all canonical records: identity and tenancy, publications, evidence spans, claims, conditions, experiments, results, entities, relationships, citations, conflict assessments, hypotheses, execution and governance records, audit events and the outbox.
- Schema changes go through **SQLAlchemy models + Alembic migrations** using expand-and-contract (no destructive change that requires all instances to update at once).
- Invariants are enforced in the database where feasible: foreign keys (composite with `tenant_id`), check constraints, immutability triggers for evidence spans, assets, parse runs and finished extraction runs (I2, I3), and constraint triggers for accepted items (I1, I4, I13, I14).
- **Row-level security** is enabled on tenant-owned tables as defence in depth (ADR-017).
- The application connects with non-owner roles that cannot bypass RLS and have no UPDATE/DELETE grants on immutable tables.
- Other stores (Qdrant, graph projection tables, GraphRAG artifacts, Redis, the checkpointer) hold only derived or ephemeral data.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Graph database as canonical store | Weak fit for transactional, constraint-heavy records and RLS-style isolation; graph traversal can be served by a projection (ADR-008). |
| Document database | Invariants spanning several collections are hard to enforce transactionally. |
| SQLite | Suitable for a future single-user local desktop mode behind the same repository ports (ADR-019), not for multi-tenant hosting. |

## Consequences

**Positive**

- One transactional boundary for canonical data and the outbox (ADR-018).
- Mature tooling for backups, point-in-time recovery, RLS and migrations.

**Negative / costs**

- Database triggers add logic outside Python that must be tested and documented.
- Large text (full paper text) is kept in object storage, not in rows, to control table size.

## Security implications

RLS plus application-level filtering gives two independent tenant checks. Separate roles for API, each worker type, migrations and read-only analytics. Audit events for sensitive operations are written in the same transaction as the change.

## Operational implications

Backups with tested restore are mandatory before external users (restore drill in M11). Slow-query monitoring, connection pooling and storage growth alerts are required. Managed PostgreSQL is acceptable in hosted environments.

## Migration implications

The initial schema is created in M2 from the ontology's storage mapping (ontology §8). Later changes follow expand-and-contract.

## Validation criteria

- [ ] A paper can be registered, versioned and given claims with evidence with no LLM involved (M2 exit check).
- [ ] Tests prove the application role cannot UPDATE an evidence span or change a version's `content_hash` (I2, I3).
- [ ] A test inserting an accepted claim without verified support evidence fails (I1).
- [ ] Every migration runs forward on a copy of the previous schema with data, in CI.
- [ ] A restore from backup into a clean instance is demonstrated.

## Reconsider when

A canonical workload cannot meet its latency or throughput target after indexing, partitioning and tuning, and the evidence is recorded in a new ADR.

## Related documents

- [Scientific Ontology](../research/scientific-ontology.md)
- ADR-008, ADR-010, ADR-017, ADR-018
