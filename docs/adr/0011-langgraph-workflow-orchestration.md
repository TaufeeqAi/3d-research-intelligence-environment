# ADR-011: LangGraph for stateful AI workflow orchestration

| Field | Value |
|---|---|
| ID | ADR-011 |
| Title | LangGraph for stateful AI workflow orchestration |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M3 Ingestion and extraction (research workflows from M4) |
| Amended by | ADR-021: ingestion (workflow A) runs as a PostgreSQL-backed stage pipeline. ADR-022: the baseline of question answering (workflow B) runs as a bounded in-process pipeline |

## Context

The system runs multi-step workflows that mix deterministic code and narrowly scoped LLM calls: document ingestion (validate → parse → extract → verify → resolve entities → persist → index), research question answering, contradiction investigation, and gap and hypothesis development. These workflows need typed state, retries, budgets, durable checkpoints, resumption after failure, and pauses for human review. The architecture rejects free-form multi-agent systems in favour of explicit workflow nodes.

## Problem

Which orchestration framework runs these workflows, and what are the rules for using it?

## Decision

- Use **LangGraph** for stateful workflows: ingestion (workflow A), research query and synthesis (B), GraphRAG querying (C), contradiction investigation (D), and gap and hypothesis development (E).
- Workflows are **explicit graphs** of nodes with typed state. No unconstrained agent-to-agent conversation.
- **Nodes call application services** (ADR-005). They do not query databases directly and do not hold canonical scientific records in workflow state; state holds identifiers and intermediate results only.
- Every workflow has: a recursion/step limit, per-node timeouts, explicit retry policies by failure class, token and cost budgets per run, idempotent nodes, and durable checkpoints (ADR-012).
- Human review uses **interrupts** and resumes through `POST /api/v1/runs/{id}/resume`; progress is streamed as SSE events.
- Tools available to LLM nodes are allowlisted per workflow. Ingestion and research workflows receive no administrative or side-effecting infrastructure tools (ADR-020).
- Each run is recorded (`extraction_runs`, `research_runs`, …) with model, prompt and schema versions.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Celery pipeline with explicit stage state for ingestion; LangGraph only for interactive workflows (launch-plan choice) | Ingestion is largely deterministic, so a plain task pipeline may be simpler. Preferred if ingestion needs no interrupts beyond `NEEDS_REVIEW`, or if LangGraph adds measurable overhead at batch scale. The ingestion state machine (ontology §5.3) is kept in PostgreSQL either way, so this switch stays cheap. |
| Temporal or another general durable-execution engine | Strong durability guarantees; an additional platform to operate and less LLM-specific tooling. Reconsider if workflow durability requirements exceed what the checkpointer provides. |
| Hand-written state machines | Full control, but retries, checkpoints, interrupts and streaming would be rebuilt by hand. |
| Autonomous multi-agent frameworks | Hard to bound, test and audit; contrary to the charter. |

## Consequences

**Positive**

- One workflow model for long-running and interactive AI work, with interrupts and resumption.
- Clear node boundaries for tracing and evaluation.

**Negative / costs**

- Dependence on a fast-moving library; versions must be pinned and upgrades tested with replay tests.
- Two kinds of state (workflow checkpoints and canonical records) must be kept apart by discipline.

## Security implications

Document content entering prompts is treated as untrusted data (ADR-020). Tool allowlists and budgets limit the impact of prompt injection. Tenant context is part of run state, set from authenticated context, and checked again by application services.

## Operational implications

Metrics per workflow: duration, retries, interrupts, failed nodes, tokens and estimated cost. Trace context propagates through nodes (ADR-015).

## Migration implications

Because nodes call application services, moving a workflow to another orchestrator means rewriting the graph wiring, not the business logic.

## Validation criteria

- [ ] Workflow tests cover each transition, retry policy, timeout and interrupt/resume path.
- [ ] Killing a worker mid-run and restarting resumes from the last checkpoint without duplicate canonical records.
- [ ] A run exceeding its token budget stops gracefully with a recorded `budget_exceeded` failure.
- [ ] An import-linter rule blocks database adapters from being imported in `agents/`.

## Reconsider when

Workflow or runtime demands change materially (for example, durability needs beyond the checkpointer, or measured overhead in batch ingestion).

## Related documents

- ADR-005, ADR-012, ADR-018, ADR-020
- [Scientific Ontology](../research/scientific-ontology.md) §5.3
