# ADR-008: Graph projection stored in PostgreSQL initially

| Field | Value |
|---|---|
| ID | ADR-008 |
| Title | Graph projection stored in PostgreSQL initially |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M5 Scientific knowledge graph |

## Context

Users need to explore relationships (papers, methods, datasets, metrics, researchers, citations) and ask multi-hop questions. In the [Scientific Ontology](../research/scientific-ontology.md), relationships are canonical records with evidence or an explicit inference basis (I4), and graph structures are derived and rebuildable (I7). The initial corpus is small (30–50 benchmark papers, growing to thousands per workspace), and graph queries are expected to be bounded neighbourhoods and short paths.

## Problem

Where should the queryable graph live in the first releases?

## Decision

- Store the graph projection in PostgreSQL tables **`kg_nodes`** and **`kg_edges`**, built by the outbox consumer from canonical entities, papers, claims, results and relationships.
- `kg_nodes`: `id`, `tenant_id`, `workspace_id`, `node_type`, `canonical_ref` (the canonical record it represents), `display_name`, `properties`, `projection_version`.
- `kg_edges`: `id`, `tenant_id`, `workspace_id`, `source_node_id`, `target_node_id`, `predicate` (from the ontology §4 vocabulary), `relationship_id` (the canonical relationship it projects), `basis`, `review_status`, `qualifiers`, `projection_version`. Evidence is reached through the canonical relationship's `relationship_evidence`, not copied.
- Disputed, inferred, machine-verified and human-verified states stay distinct on edges. There is no paper-to-paper "contradicts" predicate (I9).
- Queries are **bounded**: k-hop neighbourhoods with node and edge limits, path queries with depth limits, using indexed joins and recursive CTEs.
- Whole-graph algorithms (community detection, centrality) run as **offline worker jobs** on exported subgraphs, with versioned outputs.
- Graph access goes through a graph-query port (ADR-005), so the engine can change (ADR-009).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Neo4j from the start (v2 master-plan direction) | Another stateful service plus synchronization, before any measured graph workload exists. See ADR-009 for the trigger. |
| Apache AGE (graph extension for PostgreSQL) | Keeps one database but adds an extension with its own query language and upgrade constraints; reconsider if Cypher-style queries prove necessary while staying in PostgreSQL. |
| No graph; relational queries only | Loses a uniform model for traversal, the visual explorer and graph retrieval. |

## Consequences

**Positive**

- Same transactional and RLS protections as canonical data.
- No additional database to operate.

**Negative / costs**

- Deep or unbounded traversals and some graph algorithms are slower or unavailable in SQL.
- The projection duplicates some data and needs reconciliation.

## Security implications

`kg_nodes` and `kg_edges` carry `tenant_id` and are covered by RLS. Traversal queries are always scoped by tenant and workspace from the authenticated context.

## Operational implications

Monitor projection lag and traversal latency. A rebuild command regenerates the projection for a workspace from canonical records.

## Migration implications

Introduced in M5. Moving to a graph engine later means implementing the graph port and rebuilding from canonical records (ADR-009).

## Implementation notes (M5)

Built as decided, with these refinements ([Scientific Knowledge Graph](../architecture/knowledge-graph.md)):

- Columns: `kg_nodes` holds `node_type`, `canonical_id`, `label`, `paper_id` and `properties`; both tables reference a `projection_versions` row instead of holding a version number. Node and edge ids are derived from what they stand for, so writing again is a no-op.
- Besides the ontology predicates, the projection has **structural edges** (`HAS_VERSION`, `HAS_EXPERIMENT`, `HAS_RESULT`, `RESULT_FOR`, `MENTIONS`) read off foreign keys and entity mentions. They name the record they restate (`record_type`, `record_id`) and carry no basis or review status. A check requires every edge to name exactly one canonical source: a relationship, a citation (for `CITES`) or a record.
- Claims are not nodes yet; papers, versions, experiments, results and entities are.
- Edges carry up to ten evidence span ids in their qualifiers, for traversal and graph retrieval. The canonical record's evidence links remain the authority.
- Traversal is breadth-first with one indexed query per level rather than recursive CTEs, so every level can apply the node and edge limits and the project scope.
- Updates are incremental per paper on outbox events; `rebuild-graph` builds a new projection version and drops the old one in one transaction, and `check-graph` compares fingerprints and lists provenance problems.

## Validation criteria

- [x] Every edge resolves to a canonical relationship with evidence or an inference basis, or to the citation or record it restates. Enforced by check constraints, and verified by `check-graph` (`test_every_edge_has_provenance_and_a_rebuild_gives_the_same_graph`); `test_derived_relationships_name_their_basis_and_evidence` checks that each evidence-based relationship has evidence and each inference names its rule and inputs. *The nightly run in staging is open until a staging environment exists.*
- [x] Drop-and-rebuild of a workspace projection reproduces the same nodes and edges: equal fingerprints before and after `rebuild-graph`, and after merges, reversals and reviews applied incrementally (same test, `test_a_merge_moves_the_edges_and_undoing_it_restores_them`, `test_deriving_again_changes_nothing`).
- [x] Cross-tenant traversal tests pass (`test_another_tenant_cannot_reach_the_graph`, `test_a_project_limits_what_the_graph_shows`).
- [ ] Graph retrieval improves at least one measured relational task in the benchmark (configuration D vs C) before graph retrieval is enabled by default. *Met on the relational fixture: on three citation questions Recall@10 is 0.00 for C and 1.00 for D (`test_graph_retrieval_improves_on_hybrid_on_the_relational_fixture`). The fixture is synthetic and D costs rank on some lookup questions, so graph retrieval stays off by default until the curated benchmark measures it.*

## Reconsider when

Measured bounded-traversal latency misses its target after indexing, or a required graph algorithm cannot run as an offline job (see ADR-009).

## Related documents

- [Scientific Ontology](../research/scientific-ontology.md) §3.7, §4, §6
- ADR-009, ADR-013, ADR-018
