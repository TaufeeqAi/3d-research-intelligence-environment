# ADR-013: GraphRAG as a derived indexing and retrieval subsystem

| Field | Value |
|---|---|
| ID | ADR-013 |
| Title | GraphRAG as a derived indexing and retrieval subsystem |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M6 GraphRAG (only if the benchmark gate passes) |

## Context

GraphRAG approaches build entity and relationship representations, detect communities and generate community summaries to answer corpus-level questions ("what are the recurring approaches to long-horizon prediction?"). They can help multi-hop and corpus-level questions, but indexing is LLM-intensive and summaries are model-generated text, not evidence. The canonical graph already exists (ADR-008).

## Problem

What role does GraphRAG play, and under what conditions is it built and used?

## Decision

- GraphRAG is a **derived** indexing and retrieval subsystem. It is **not** the canonical extraction pipeline and **not** a source of evidence.
- Its input is the canonical graph projection (accepted entities, relationships and claims), through a graph-to-GraphRAG adapter. The implementation (e.g. Microsoft GraphRAG or another library) sits behind a retrieval port and is replaceable.
- **Community summaries are navigation and retrieval aids.** Before any scientific assertion is made, the workflow retrieves the original evidence spans; answers cite those spans, never summaries (Evidence Policy §3).
- Every index build records: corpus snapshot, configuration, model, prompt versions, build status and `projection_version`. Indexes are rebuildable.
- Adoption order: (1) hybrid RAG + structured graph retrieval, (2) local graph retrieval, (3) local GraphRAG, (4) global GraphRAG, (5) DRIFT-style or other advanced modes, each only after benchmark evidence.
- The query router sends simple questions (paper lookup, DOI, single-paper facts) to cheaper paths; GraphRAG is never mandatory for them.
- Indexing is selective and budgeted (per-build token and cost caps).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Use GraphRAG as the main extraction pipeline | Its entities and relationships would bypass the evidence model and verification. |
| Build global GraphRAG first | High indexing cost before knowing if it beats hybrid + graph retrieval. |
| Never use GraphRAG | Possible outcome; decided by the benchmark, not in advance. |

## Consequences

**Positive**

- Corpus-level questions can be explored without weakening provenance.
- Cost is spent only where evaluation shows benefit.

**Negative / costs**

- Another versioned artifact set to build, store and invalidate when the corpus changes.
- Indexing cost can escalate with corpus size; budgets and selective indexing are required.

## Security implications

Indexes and summaries are tenant-scoped; communities never mix tenants. Summaries contain model-generated text derived from tenant data and are protected like tenant data.

## Operational implications

Track index build cost, duration and staleness (corpus changes since the last build). Rebuilds run as maintenance jobs.

## Migration implications

Because GraphRAG is derived and behind a port, it can be removed or replaced without touching canonical data.

## Validation criteria

- [ ] Benchmark configuration E (hybrid + graph + GraphRAG) is compared with D (hybrid + graph) on answer correctness, evidence recall, citation support, latency, tokens and cost.
- [ ] GraphRAG is enabled for a question category only if E beats D on that category by a margin agreed before the run.
- [ ] No answer citation points to a community summary (automated citation check).
- [ ] Simple-question categories are routed without GraphRAG (router test).

## Reconsider when

Evaluation identifies a better approach for corpus-level questions, or index cost per workspace exceeds its budget.

## Related documents

- ADR-007, ADR-008, ADR-014
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §3, §7
