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

## Implementation (2026-12-14)

How the decision was carried out in M6 ([GraphRAG and Corpus Intelligence](../architecture/graphrag.md)):

- **No external GraphRAG library.** The adapter (`graphrag-adapter-1`) turns the projection into a weighted graph of papers and entities whose links keep their relationships, citations and evidence spans; communities come from a deterministic hierarchical Louvain (`louvain-1`); reports are extractive by default (`extractive-1`) or written by Claude. All of it is in the application's own layers, behind the retrieval service, and can be replaced without touching canonical data.
- **Accepted relationships only, by default.** The review policy `accepted` admits machine- or human-verified relationships; citations and entity mentions count as weaker ties.
- **Reports cannot lead elsewhere than the graph.** Every finding carries the record and span identifiers of the links it rests on; a model finding that names no link with evidence is dropped, and a model report with no grounded finding is replaced by the extractive one.
- **Global search is lexical**, not a model map-reduce over reports: reports are ranked by BM25 on the words that tell communities apart, and the evidence of the chosen communities is retrieved. Local search starts from the names in the question. Both return evidence spans that are fused with the text ranking.
- **Every build records** its configuration, the versions of adapter, algorithm and reporter (model, prompt version and SHA-256), the projection version, a fingerprint of its input, counts, tokens and cost. A build whose input, configuration and versions are unchanged is skipped. Graph changes mark the current build stale; a stale build is served and says so.
- **Routing** (ADR-024) proposes GraphRAG only for questions that are not about one paper's own content; GraphRAG runs only where the deployment enables it (`RESEARCH_ROUTED_PATHS`, off by default) or the request requires it.
- DRIFT search was not built.

## Validation criteria

- [ ] Benchmark configuration E (hybrid + graph + GraphRAG) is compared with D (hybrid + graph) on answer correctness, evidence recall, citation support, latency, tokens and cost. *Retrieval metrics of E and R against C and D are measured on a synthetic fixture only; answer-level metrics, latency and cost are not compared, and the curated benchmark does not exist.*
- [ ] GraphRAG is enabled for a question category only if E beats D on that category by a margin agreed before the run. *Open: GraphRAG is off by default until this is shown.*
- [x] No answer citation points to a community summary (`test_an_answer_cites_community_evidence_and_names_the_communities_it_searched`: every citation resolves to a span of a paper, none is report text).
- [x] Simple-question categories are routed without GraphRAG (router unit tests; on the fixture, routed configuration R takes no GraphRAG path for the single-paper questions).

## Reconsider when

Evaluation identifies a better approach for corpus-level questions, or index cost per workspace exceeds its budget.

## Related documents

- ADR-007, ADR-008, ADR-014
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §3, §7
