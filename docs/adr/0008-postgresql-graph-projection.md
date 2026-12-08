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

## Validation criteria

- [ ] Every edge resolves to a canonical relationship with evidence or an inference basis (integrity check run in CI on fixtures and nightly in staging).
- [ ] Drop-and-rebuild of a workspace projection reproduces the same nodes and edges.
- [ ] Cross-tenant traversal tests pass.
- [ ] Graph retrieval improves at least one measured relational task in the benchmark (configuration D vs C) before graph retrieval is enabled by default.

## Reconsider when

Measured bounded-traversal latency misses its target after indexing, or a required graph algorithm cannot run as an offline job (see ADR-009).

## Related documents

- [Scientific Ontology](../research/scientific-ontology.md) §3.7, §4, §6
- ADR-009, ADR-013, ADR-018
