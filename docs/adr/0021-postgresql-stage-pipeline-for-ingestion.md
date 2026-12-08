# ADR-021: A PostgreSQL-backed stage pipeline for ingestion

| Field | Value |
|---|---|
| ID | ADR-021 |
| Title | A PostgreSQL-backed stage pipeline for ingestion |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M3 Ingestion and extraction |
| Amends | ADR-011 (workflow A only), ADR-018 (choice of queue) |

## Context

ADR-011 chose LangGraph for every stateful workflow, ingestion (workflow A) included, and listed a plain stage pipeline as the alternative to prefer "if ingestion needs no interrupts beyond `NEEDS_REVIEW`". ADR-018 left the delivery queue open (Celery or Dramatiq with Redis, or a PostgreSQL-backed queue) behind a small port.

Building workflow A showed that:

- its stages are fixed and run in order: there is no branching that a model decides;
- its only human interrupt is `NEEDS_REVIEW`, which is already a state of the job;
- the ingestion state machine (ontology §5.3) has to live in PostgreSQL anyway (ADR-018), with the failed stage, failure class and attempt count;
- canonical records and the job's move to the next stage must commit together, which a checkpointer outside that transaction cannot provide.

## Problem

How does workflow A run durably, resume at the stage that failed, and never write the same canonical records twice, with the least machinery?

## Decision

- **Workflow A is a stage pipeline in the application layer** (`app/application/ingestion/pipeline.py`), not a LangGraph graph. Each stage reads what earlier stages produced, does its work, and commits the job's move to the next stage. LangGraph remains the choice for the interactive workflows B to E (ADR-011).
- **The job row is the checkpoint.** `ingestion_jobs.stage_outputs` holds the identifiers each finished stage produced (parse run, extraction run, artifact keys). A retry resumes at `failed_stage` with those outputs.
- **Stages that write canonical records do it in the same transaction as the job's move.** PARSING stores the parse run with its sections, tables and figures; PERSISTING stores spans, entities, claims, questions, experiments and results, finishes the extraction run and writes the outbox event. Either the stage happened completely or not at all.
- **Expensive outputs are reused, not repeated.** A parse is reused for the same file, parser version and settings hash. A succeeded extraction is reused for the same parse and the same extractor identity hash (provider, model, prompt, schema, settings), enforced by a partial unique index. Reuse is what makes repeated ingestion idempotent.
- **The queue is PostgreSQL** (`FOR UPDATE SKIP LOCKED`). Workers find work across tenants only through three `SECURITY DEFINER` functions, `claim_ingestion_job`, `claim_outbox_events` and `complete_outbox_event`, which return identifiers and leases. The work itself runs in a unit of work scoped to the job's tenant under row-level security (ADR-017).
- **Leases, not locks.** A claimed job carries `lease_owner` and `lease_expires_at`; every save checks the row version. A cancelled job, or one whose lease expired and was taken over, makes the old worker stop at its next save.
- **Large intermediate outputs live in object storage** under tenant-prefixed, immutable keys: the parse output, the extractor's raw answer and the verification record. Their hashes or keys are recorded on the canonical rows.
- **The outbox relay runs in the same worker.** Events of one aggregate are delivered in the order they were written. INDEXING completes when the job's `paper_version.ingested` event has been delivered.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| LangGraph for workflow A (ADR-011) | A second store of progress (the checkpointer) beside the job row, and no single transaction for "records written" plus "stage done". Its strengths (model-directed branching, interrupts with arbitrary state) are not needed here. |
| Celery or Dramatiq with Redis | Another moving part whose messages are not the record of what happened; a sweeper would still have to re-enqueue from job state. Redis stays available for caching. |
| One transaction for the whole job | Holds locks during parsing and model calls (minutes), and loses all work when the last step fails. |

## Consequences

**Positive**

- One place to see a job's progress, history and failure: its row.
- Retrying by stage, reuse, cancellation and lease takeover are plain SQL with tests.
- No extra infrastructure to operate.

**Negative / costs**

- Queue throughput is bounded by PostgreSQL. A claim is one indexed `UPDATE`; this is adequate well past the planned corpus sizes, and the dispatch port keeps a later move possible.
- Workers poll. The poll interval (`RESEARCH_WORKER_POLL_SECONDS`) trades latency for idle queries.

## Security implications

The three cross-tenant functions are the only paths besides `resolve_principal` that see more than one tenant. They return identifiers, leases and event envelopes, never document content. The parser runs in the sandbox of ADR-020. Object keys are derived by the backend, always begin with the owning tenant, and a tenant-scoped store refuses any other key.

## Operational implications

Run one or more `python -m app.worker` processes beside the API. Watch: jobs per state, age of the oldest ready job, retries and failures by class, outbox backlog and age. A job stuck in a working state with an expired lease is picked up by the next worker automatically.

## Migration implications

Migration `0003` adds the job's stage outputs, options, lease and timing columns, the transition trigger, the three functions and the extraction-run identity hash, and fills them for existing rows. If ingestion later needs model-directed branching, a stage can call a LangGraph graph without changing the job model.

## Validation criteria

- [x] Ingesting the same file again creates no duplicate canonical records (`test_repeated_ingestion_does_not_duplicate_records`).
- [x] A failed job is retried from the stage that failed, without repeating earlier stages (`test_a_failed_job_is_retried_from_the_stage_that_failed`).
- [x] Every accepted claim resolves to its paper version and exact source location (`test_an_uploaded_paper_becomes_verified_claims_with_resolvable_evidence`).
- [x] Events of one aggregate are delivered in order (`test_outbox_events_of_one_aggregate_are_delivered_in_order`).

## Reconsider when

Ingestion needs model-directed branching or human interrupts other than `NEEDS_REVIEW`, or queue throughput becomes a measured bottleneck.

## Related documents

- ADR-011, ADR-017, ADR-018, ADR-020
- [Ingestion and extraction](../architecture/ingestion.md)
- [Scientific Ontology](../research/scientific-ontology.md) §5.3
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md)
