# ADR-015: OpenTelemetry for vendor-neutral instrumentation

| Field | Value |
|---|---|
| ID | ADR-015 |
| Title | OpenTelemetry for vendor-neutral instrumentation |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M1 Engineering foundation (basic), M11 (full) |

## Context

A single research request crosses many components: authentication, query classification, retrieval planning, Qdrant, PostgreSQL, graph queries, reranking, LLM synthesis, counterevidence retrieval and citation validation, sometimes continuing in background workers and LangGraph nodes. Diagnosing latency, cost or failures needs traces that follow the request across processes. The monitoring backend may change (ADR-016).

## Problem

How is the system instrumented so traces, metrics and logs are consistent and not tied to one vendor?

## Decision

- Use **OpenTelemetry SDKs** in the API, all workers, LangGraph nodes and the frontend (through `packages/telemetry`). Export through the **OpenTelemetry Collector**.
- Instrument from the first commit (M1): HTTP server and client, database, Redis, Qdrant calls, LLM provider calls and application-service boundaries.
- **Propagate trace context** across asynchronous boundaries: the W3C `traceparent` is stored on job records and outbox events and restored by workers and LangGraph nodes.
- Use stable span and metric names (e.g. `research_retrieval_duration_seconds`, `research_llm_tokens_total`).
- **Cardinality rule:** paper IDs, user IDs, query text and thread IDs are never metric labels. Protected identifiers may appear in traces and logs.
- **Redaction rule:** full paper text, raw prompts and sensitive model outputs are not exported to general-purpose telemetry by default. Token counts, sizes, hashes and IDs are exported instead. A restricted, opt-in debug channel with short retention may be added later by ADR.
- Logs are structured (JSON) and carry trace and span IDs.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Vendor-specific agents | Locks instrumentation to one backend. |
| Logs only | No cross-process latency picture; hard to correlate LangGraph nodes with HTTP requests. |
| LLM-specific tracing products only | Useful for prompt debugging but do not cover the whole system; could be added as an additional exporter if needed. |

## Consequences

**Positive**

- One instrumentation layer regardless of backend; switching backends is an exporter change.
- End-to-end traces across API, workers and workflows.

**Negative / costs**

- Instrumentation overhead and sampling decisions must be tuned.
- Redaction rules must be reviewed whenever new attributes are added.

## Security implications

Telemetry can leak tenant data; the redaction and cardinality rules above are mandatory, and telemetry access is restricted. Tenant ID may be recorded on traces for support, not as a metric label in shared dashboards unless bounded.

## Operational implications

The Collector is a deployed component with its own health monitoring. Sampling policy: keep all error traces, sample successful ones at a configurable rate.

## Migration implications

Exporters can be added or swapped in Collector configuration without code changes.

## Validation criteria

- [ ] A trace for one research question shows connected spans from HTTP request through retrieval, LLM synthesis and citation validation, including any worker hop (M1 basic, M4 full). M11: shown for the built-in rules (`test_one_trace_follows_a_question_through_every_step_of_its_answer`) and for the worker hop of an upload (`test_one_trace_follows_a_paper_from_its_upload_to_the_index`); not yet with a real model.
- [x] A test asserts no metric uses a forbidden high-cardinality label (`test_no_label_identifies_a_customer_a_person_a_document_or_a_request`; values outside the closed sets are recorded as `other`).
- [x] A test asserts prompt text and document text are not present in exported span attributes by default (`test_nothing_anybody_wrote_is_in_any_telemetry`, which also covers logs and metrics).

## Reconsider when

Only if OpenTelemetry stops being a maintained, widely supported standard.

## Related documents

- ADR-016, ADR-018
- [Security and Data Governance](../security/security-and-data-governance.md)
