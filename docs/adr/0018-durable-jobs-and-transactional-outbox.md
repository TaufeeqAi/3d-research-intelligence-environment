# ADR-018: Durable jobs and a transactional outbox for asynchronous work

| Field | Value |
|---|---|
| ID | ADR-018 |
| Title | Durable jobs and a transactional outbox for asynchronous work |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M2 (outbox table), M3 (jobs and consumers) |
| Amended by | ADR-021: the queue is PostgreSQL (`SKIP LOCKED` with leases) |

## Context

Ingestion, indexing, graph projection, evaluation and maintenance run asynchronously. PostgreSQL (canonical records) and Qdrant / graph projection / GraphRAG (derived indexes) do not share a transaction, so a crash between "save claim" and "update index" can leave them inconsistent. Retried jobs must not create duplicate canonical records.

## Problem

How is asynchronous work made durable and idempotent, and how do derived indexes stay consistent with canonical data?

## Decision

- **Job state lives in PostgreSQL.** `ingestion_jobs` and run records (`extraction_runs`, `research_runs`, `evaluation_runs`) hold status, stage, attempt count, failure class and `tenant_id`. The queue only delivers work; it is not the record of what happened.
- **Queue technology** for delivery is chosen in M1 from candidates such as Celery or Dramatiq with Redis, or a PostgreSQL-backed queue, behind a small dispatch port. Whichever is chosen, a lost message must be recoverable from job state (a sweeper re-enqueues stale jobs).
- **Transactional outbox:** in the same transaction that writes canonical records, the service writes `outbox_events` rows (event type, aggregate reference, payload, `traceparent`). An outbox consumer reads unprocessed events in order per aggregate, updates Qdrant, the graph projection and other projections, records the `projection_version`, and marks events processed.
- **Idempotency everywhere:** canonical writes use deterministic keys (e.g. paper version + extraction run + item hash); projection writes use stable IDs (e.g. `chunk_id` + embedding model) so replays are harmless. Handlers tolerate duplicate delivery.
- **Retries** are bounded, use backoff, and differ by failure class (`provider_error` retries; `invalid_input` does not). Retrying restarts from the failed stage.
- **Reconciliation and replay:** a maintenance job compares canonical records with each projection and repairs drift; a full reindex or replay from canonical data is always possible (I7).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Dual writes (write PostgreSQL then Qdrant in the request) | Inconsistent on partial failure; no replay. |
| Kafka (+ Debezium change data capture) | Replayable streams for many consumers, but heavy to operate. Adopt when several independent consumers need replayable streams, outbox throughput limits are measured, or a customer integration needs event streaming. |
| Queue as the source of truth for job state | Messages can be lost or duplicated; job history and retries would be unobservable. |

## Consequences

**Positive**

- Canonical data and outbox events commit atomically; projections catch up after any crash.
- Jobs are observable and retryable by stage.

**Negative / costs**

- Projections are eventually consistent; the UI must show indexing status.
- Outbox table growth needs pruning of processed events after a retention period.

## Security implications

Outbox payloads contain IDs and minimal data, not document text. Consumers re-derive tenant context from canonical records (ADR-017).

## Operational implications

Monitor outbox backlog and age (projection lag), job queue age, retries and failures by class. Alerts on stalled consumers. Runbooks for replay and full reindex.

## Migration implications

The outbox table is created in M2. Moving to a streaming platform later means the outbox consumer publishes to that platform instead of calling projections directly.

## Validation criteria

- [ ] Re-ingesting the same paper creates no duplicate canonical records or index points.
- [ ] Killing the consumer mid-batch and restarting yields a consistent index (reconciliation reports zero drift).
- [ ] A failed stage can be retried on its own without repeating completed stages.
- [ ] A full reindex from canonical data reproduces the projection (hash comparison).

## Reconsider when

Several independent consumers need replayable streams, outbox throughput limits are measured, or a customer integration requires event streaming.

## Related documents

- ADR-001, ADR-007, ADR-008, ADR-011, ADR-015
- [Scientific Ontology](../research/scientific-ontology.md) §3.9, §5.3
