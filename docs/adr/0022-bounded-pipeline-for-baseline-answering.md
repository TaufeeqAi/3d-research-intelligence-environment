# ADR-022: A bounded in-process pipeline for baseline question answering

| Field | Value |
|---|---|
| ID | ADR-022 |
| Title | A bounded in-process pipeline for baseline question answering |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M4 Retrieval and baseline RAG |
| Amends | ADR-011 (workflow B, baseline only) |

## Context

ADR-011 chose LangGraph for the interactive workflows, with research question answering (workflow B) starting at M4. The reasons were typed state, retries, budgets, durable checkpoints, resumption after failure, pauses for human review and progress streaming.

M4 delivers the *baseline* of workflow B: plan the retrieval, retrieve, draft an answer from the retrieved passages, check every quotation and number in code, check support where a statement says more than its quotation, and return the answer with its evidence bundle. Building it showed that the baseline:

- runs its steps in a fixed order, with no branch that a model decides and no loop;
- takes seconds, inside one request: a fixed number of passages, a fixed number of statements, at most two model calls (the draft and one batched support check);
- has no human interrupt: a statement that cannot be established is returned as unsupported, not sent to a review queue;
- uses no tools: the model sees passages and returns a structured draft.

None of what LangGraph and a checkpointer (ADR-012) provide is exercised by such a run. The baseline is also the control for the retrieval comparison (Benchmark Specification §8): it should contain as little machinery as possible, so that what later configurations add can be measured against it.

## Problem

How does the baseline of workflow B run, record what it did and stay within its limits, without committing to an orchestration runtime that it does not yet need?

## Decision

- **The baseline of workflow B is an application service** (`app/application/research/service.py`), not a LangGraph graph. Its steps are ordinary method calls in a fixed order:

  ```text
  question → plan → retrieve → draft → locate quotations (V1) → locator rules (R1–R4)
           → compare numbers (V2) → check support (V3, when needed) → answer + evidence bundle
  ```

- **The run row is the record.** A `research_runs` row is written before the work starts, with the question, the settings and the versions of everything involved (embedding model, sparse encoder, chunker, collection, planner, reranker, fusion, synthesizer and prompt hash, support verifier). It is finished with either the answer or a failure class. Finished runs are immutable (database trigger).
- **Every step is bounded.** Passages per answer, statements per answer, sub-queries per plan, and a token budget that is checked before a model is called and again on what it reports. A run over budget ends as `failed` with `budget_exceeded`.
- **The model proposes; code decides.** The synthesizer returns a draft. A statement reaches the user as supported only when every quotation was found inside the passage it names, the resulting span resolves under the locator rules, and every number of the statement is printed in its quotations. A statement that is not itself a quotation also needs the independent support check. Everything else is returned under `unsupported` with the reason (Evidence and Citation Policy §7).
- **Ports keep the steps replaceable.** `QueryPlanner`, `Embedder`, `ChunkIndex`, `Reranker`, `Synthesizer` and `SupportVerifier` are ports (ADR-005). The default adapters need no model: a rule-based planner, a feature-hashing embedding and a synthesizer that answers only in quotations. Claude adapters exist for the draft and the support check.
- **LangGraph remains the choice** for what the baseline does not do: answers that iterate (search again after reading), pause for a person, call tools, or run longer than a request (workflows B beyond the baseline, C, D and E). When that is built, the steps of this service become nodes; they already call application services and hold identifiers, as ADR-011 requires.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| LangGraph for the baseline (ADR-011 as written) | A runtime, a checkpointer and their failure modes for a run with no branch, no interrupt and no resumption point worth keeping. It would also sit inside the control condition of the retrieval experiment. |
| A background job with polling, like ingestion (ADR-021) | The run takes seconds. A queue adds latency and a second request for no durability gain; the run row already records the outcome. Reconsider when answers take longer than a request should. |
| Let the model call a search tool and decide when to stop | Unbounded, harder to evaluate, and it lets document content steer retrieval. The charter rejects free-form agent loops. |

## Consequences

**Positive**

- The baseline is small enough to read in one sitting and to test without a model.
- The control condition of the retrieval experiment contains no orchestration overhead.
- No new infrastructure at M4.

**Negative / costs**

- A run does not survive a process restart: it stays `running` and has to be asked again. Acceptable while a run takes seconds; not acceptable for long-running research.
- No cancellation yet.
- Workflow B will exist in two forms for a while: this baseline and, later, a graph.

**Amended in M8: progress streaming.** The web workspace needed progress while an answer is built (requirement C1). `POST .../research-runs/stream` runs the same service on a thread and sends each finished stage as a server-sent event, then the stored run. The steps, their bounds and the run row are unchanged; a client that disconnects does not stop the run, which is stored as usual. Streaming stage completions therefore no longer counts as a reason to move to LangGraph; streaming partial output inside a stage would.

## Security implications

Passages are untrusted document text (ADR-020). They are sent to a model inside a delimited data block with markup escaped, with a system prompt that says nothing inside is an instruction, without tools, and with a structured-output schema. The planner never sees document content. Whatever the model returns is checked in code against the stored parse before it is shown. Retrieval is filtered by tenant, workspace and the project's papers on the server, and chunk text is read from PostgreSQL under row-level security (ADR-007, ADR-017).

## Operational implications

Per run: duration, retrieval mode, passages, statements kept and refused by reason, tokens and estimated cost, all in the run row. A rise in `unsupported` by reason is the first signal that a model or prompt change made answers worse. With the Claude synthesizer, provider failures end the run as `failed` with `provider_error`; the SDK retries transient errors first.

## Migration implications

None for data: `research_runs` and `research_run_citations` are what a graph-based run would also write. Moving to LangGraph means wiring the existing steps as nodes and adding the checkpointer of ADR-012.

## Validation criteria

- [x] An answer's citations resolve to their paper version and exact location, independently of the run (`test_an_answer_cites_spans_that_resolve_in_the_paper`).
- [x] A made-up quotation, a wrong number, an unknown passage and a quotation attributed to the wrong passage are all refused (`test_statements_that_cannot_be_established_are_kept_out_of_the_answer`).
- [x] A paraphrase is shown as supported only when the support check says so (`test_a_paraphrase_is_supported_only_when_the_support_check_says_so`).
- [x] Work over the token budget is refused before a model is called (`test_work_over_the_token_budget_is_refused_before_a_model_is_called`).
- [x] A failed provider leaves a failed run, not a missing one (`test_a_failed_provider_leaves_a_failed_run`).
- [ ] The Claude synthesizer and support verifier are measured on the curated benchmark (citation support precision, answer correctness).

## Reconsider when

An answer needs more than one retrieval round, a human decision, a tool, progress streaming, or more time than a request should take.

## Related documents

- ADR-005, ADR-007, ADR-011, ADR-012, ADR-020, ADR-021
- [Retrieval and baseline question answering](../architecture/retrieval.md)
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §6, §7
- [Benchmark Specification](../research/benchmark-specification.md) §8
