# ADR-007: Qdrant for dense, sparse and hybrid retrieval

| Field | Value |
|---|---|
| ID | ADR-007 |
| Title | Qdrant for dense, sparse and hybrid retrieval |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M4 Retrieval and baseline RAG |

## Context

Research questions need both semantic retrieval (concepts phrased differently) and exact-term retrieval (model names, dataset names, metric acronyms such as "FVD" or "K600"). Retrieved chunks must link back to exact paper versions and evidence locators. Indexes are derived projections and must be rebuildable from PostgreSQL (ontology invariant I7). Tenant filtering must be enforced by the backend.

## Problem

Which engine stores and queries the derived vector and lexical indexes?

## Decision

- Use **Qdrant** for dense vectors and sparse vectors, using its hybrid query support (multiple prefetch queries fused, e.g. by reciprocal rank fusion). Exact fusion and reranking settings are chosen by benchmark, not by default.
- Each point carries a payload with at least: `chunk_id`, `tenant_id`, `workspace_id`, `paper_id`, `paper_version_id`, `parse_run_id`, `page_number`, `section`, `chunk_type`, `embedding_model`, `content_hash`, `projection_version`.
- Project-level filtering is applied by the backend from the project's paper selection (`project_papers`), because extractions are workspace-scoped (ontology §2). A single `project_id` in the payload is not sufficient.
- The backend **always** adds `tenant_id` and `workspace_id` filters from the authenticated context. Client-supplied filters are never used as authorization.
- Points are written only by the outbox consumer (ADR-018), are idempotent by `chunk_id` + `embedding_model`, and a full rebuild from PostgreSQL and object storage is supported.
- Changing the embedding model creates a new collection or named vector and a new projection version; vectors from different models are never mixed in one search.
- Qdrant is accessed only through a retrieval port (ADR-005).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| pgvector plus BM25 inside PostgreSQL (launch-plan choice) | One fewer service and transactional proximity to canonical data. Preferred if the team wants the smallest operational footprint, or if a benchmark at real corpus size shows it meets recall, latency and filtering targets. Kept as the main fallback behind the same port. |
| Elasticsearch / OpenSearch | Strong lexical search; heavier to operate; dense and hybrid quality to be validated. |
| Other vector databases (e.g. Weaviate, Vespa) | Viable; no evidence they serve this workload better. |

## Consequences

**Positive**

- Dense, sparse and hybrid retrieval in one engine with payload filtering.
- Indexes can be dropped and rebuilt without touching canonical data.

**Negative / costs**

- An extra stateful service to run, back up (or rebuild) and monitor.
- Consistency with PostgreSQL is eventual; the outbox and reconciliation are required.

## Security implications

Qdrant is not reachable from clients; only backend adapters hold credentials. Tenant isolation is tested on every search path (cross-tenant negative tests). Strict-isolation customers may require dedicated collections or shards (ADR-017). Payloads contain identifiers and short text only as needed; full documents remain in object storage.

## Operational implications

Monitor query latency, index health and projection lag (outbox age). Rebuild time for the full corpus is measured and documented.

## Migration implications

Because the index is derived, switching engines means implementing the retrieval port for the new engine and rebuilding from canonical data.

## Validation criteria

- [ ] Benchmark runs report recall@10, MRR and nDCG for keyword, dense and hybrid configurations (M4). *The harness exists and reports them with confidence intervals (`evaluate-retrieval`); it has run only on a synthetic fixture. Open until the curated benchmark exists.*
- [x] A cross-tenant test confirms a search in tenant B never returns tenant A points, even with a forged filter in the request (`test_search_and_answers_stay_inside_the_tenant`, `test_every_call_is_confined_to_its_tenant_and_workspace`). The request has no tenant or workspace filter to forge: scope comes from the authenticated context.
- [x] Rebuilding from PostgreSQL produces the same point set (`test_indexing_again_writes_nothing_and_a_rebuild_gives_the_same_index`, comparing point identifiers).
- [x] Re-running indexing for the same paper version creates no duplicate points (same test).

Implementation notes (M4): the payload carries `page_start`/`page_end` and `section_kind` in place of `page_number` and `section`, adds `chunker_version`, and holds no text; chunk text is read from PostgreSQL under row-level security. See [Retrieval and Baseline Question Answering](../architecture/retrieval.md) §4.

## Reconsider when

Benchmarks at real corpus size or operating cost favour pgvector or another engine.

## Related documents

- ADR-005, ADR-013, ADR-017, ADR-018
- [Scientific Ontology](../research/scientific-ontology.md) §2, §6
