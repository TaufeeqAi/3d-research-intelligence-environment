# ADR-009: Neo4j (or another graph engine) only when the workload requires it

| Field | Value |
|---|---|
| ID | ADR-009 |
| Title | Neo4j (or another graph engine) only when the workload requires it |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | Decision gate evaluated from M5 onward |

## Context

ADR-008 keeps the graph projection in PostgreSQL. A dedicated graph database may become worthwhile if traversal depth, graph size or algorithm needs grow. The charter's governance rule is that no scaling architecture change happens without workload or operational evidence.

## Problem

Under what conditions do we adopt a dedicated graph engine, and how do we keep that move cheap?

## Decision

- **Do not adopt Neo4j now.** Keep the graph behind a graph-query port with an engine-neutral DTO contract (nodes, edges, paths, neighbourhoods).
- Adopt a dedicated graph engine only through a new ADR that cites **at least one** of these measured triggers:
  1. p95 latency of the bounded neighbourhood or path queries used by the product misses its target for two consecutive capacity tests, after indexing and query tuning;
  2. a graph algorithm required by an accepted feature cannot run as an offline job within its freshness requirement;
  3. graph size or edge density makes projection rebuilds exceed the agreed maintenance window.
- If adopted, the graph engine remains a **derived projection**: canonical relationships stay in PostgreSQL, the engine is fed by the outbox, and it can be dropped and rebuilt (ontology I7).
- Tenant isolation must be demonstrated in the new engine before it serves any production query.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Adopt Neo4j proactively | Cost and operational load without evidence of need; risks making the graph a second source of truth. |
| Commit permanently to PostgreSQL | Ignores realistic growth; the port keeps the option open at low cost. |
| Other graph engines (e.g. Memgraph, Neptune, AGE) | Evaluated in the follow-up ADR if a trigger fires; the trigger, not the vendor, starts the decision. |

## Consequences

**Positive**

- No early operational burden; a clear, measurable path to change.

**Negative / costs**

- The graph port must avoid leaking SQL-specific behaviour into callers.
- Capacity tests must include graph queries so triggers can be detected.

## Security implications

Any new engine must support enforced tenant scoping (database-, label- or property-level) and pass the same cross-tenant tests as PostgreSQL (ADR-017).

## Operational implications

Capacity tests in M12 record graph query latency and rebuild time so the triggers can be checked.

## Migration implications

Migration = implement the graph port for the new engine, build the projection from canonical data in parallel, compare query results on a fixed query set, then switch reads. PostgreSQL projection tables are removed only in a later release (expand-and-contract).

## Validation criteria

- [ ] The graph port has a contract test suite that any engine implementation must pass. *The port exists (`GraphRepository` in `application/ports.py`, implemented for PostgreSQL), and the graph integration tests exercise it through the API; they are not yet packaged as a suite another engine can run.*
- [ ] Capacity test reports include the three trigger measurements.
- [ ] Any future graph-engine ADR attaches the trigger evidence.

## Reconsider when

Any trigger above is met.

## Related documents

- ADR-008, ADR-017, ADR-018
- [Architecture Charter](../architecture/architecture-charter.md)
