# ADR-012: Dedicated persistent checkpointer for workflow state

| Field | Value |
|---|---|
| ID | ADR-012 |
| Title | Dedicated persistent checkpointer for workflow state |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M3 Ingestion and extraction |

## Context

LangGraph workflows (ADR-011) must survive process crashes and deploys, pause for human review for hours or days, and resume. LangGraph stores this execution state through a checkpointer. Execution state is not scientific knowledge: canonical records live in PostgreSQL tables defined by the ontology, and chat or workflow memory must never become the scientific database.

## Problem

Where is workflow execution state persisted, and how is it kept separate from canonical data?

## Decision

- Use a **persistent, PostgreSQL-backed checkpointer** (the LangGraph PostgreSQL checkpointer, version pinned and validated in M3).
- Checkpoints live in a **dedicated schema** (e.g. `workflow_state`) with its **own database role**. Canonical-data roles cannot read it, and the checkpointer role cannot read or write canonical tables.
- Checkpoint state holds **identifiers, intermediate results and control data only**. Canonical records (claims, evidence, results) are written only through application services into canonical tables.
- Every checkpointed run is keyed by a run ID that maps to a canonical run record (`extraction_runs`, `research_runs`, …) carrying `tenant_id`, so ownership and access are checked through the canonical record.
- **Retention:** checkpoints of completed runs are pruned after a configurable period (proposed default: 30 days), keeping the canonical run record and its outputs. Interrupted runs are kept until resumed, cancelled or expired by policy.
- In-memory checkpointers are allowed only in unit tests.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| In-memory checkpointer | Loses all progress on restart; cannot support human interrupts. |
| Redis-backed checkpointer | Redis is designated for ephemeral cache and coordination; durability guarantees would need extra configuration and backup. |
| Same schema and role as canonical data | Blurs the line between execution state and scientific records; widens the blast radius of a workflow bug. |
| A separate database server | Stronger isolation; unnecessary at current scale. Reconsider if checkpoint load affects canonical query latency. |

## Consequences

**Positive**

- Runs resume after crashes and deploys; human review can take as long as needed.
- Clear separation between "how far a run got" and "what we know".

**Negative / costs**

- Checkpoint tables grow quickly and need pruning and monitoring.
- Checkpointer schema upgrades follow the library's releases and must be tested.

## Security implications

Checkpoints may contain excerpts of untrusted document text and model output; they are access-controlled like tenant data, excluded from general telemetry, and covered by deletion requests (deleting a tenant's data deletes its checkpoints).

## Operational implications

Monitor checkpoint table size, write latency and the count and age of interrupted runs. Pruning runs as a maintenance job. Checkpoints are included in backups but are not needed to rebuild canonical data.

## Migration implications

Library upgrades that change the checkpoint format are tested with replay tests against saved checkpoints. If a format break is unavoidable, in-flight runs are drained or restarted from their canonical run record.

## Validation criteria

- [ ] A run interrupted for human review resumes correctly after a full restart of all processes.
- [ ] A permissions test confirms the checkpointer role cannot access canonical tables and vice versa.
- [ ] Pruning removes expired checkpoints without affecting canonical run records.
- [ ] A tenant deletion test removes that tenant's checkpoints.

## Reconsider when

Checkpoint volume or write latency breaches its budget, or checkpoint load measurably affects canonical query latency.

## Related documents

- ADR-006, ADR-011, ADR-017
- [Security and Data Governance](../security/security-and-data-governance.md)
