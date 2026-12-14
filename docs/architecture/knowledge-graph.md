# Scientific Knowledge Graph

| Field | Value |
|---|---|
| Document | Scientific Knowledge Graph |
| Version | 1.0 |
| Date | 2026-12-09 |
| Owner | Scientific data architecture |
| Status | Implemented (milestone M5) |
| Related | [Scientific Ontology](../research/scientific-ontology.md) §3.7, §4, §6, §8, [Retrieval](retrieval.md), [GraphRAG and Corpus Intelligence](graphrag.md), [Ingestion and Extraction](ingestion.md), [Canonical Data Platform](data-platform.md), ADR-008, ADR-009, ADR-013, ADR-018, ADR-024 |

This document describes how the platform reads relationships and citations from ingested papers, how it keeps them as canonical records, how it projects them into a queryable graph that can always be rebuilt, how people correct the graph, and how retrieval uses it.

---

## 1. The path of a paper into the graph

```text
paper_version.ingested (outbox)                 worker → GraphProjector.handle_ingested
  derive     rules relations-1 over the version's verified records → relationships
             reader references-1 over the parse output → citations, citing sentences
             resolve this paper's entries, and earlier entries that cite this paper   PostgreSQL
  project    the papers touched: nodes and edges of each, written in place            kg_nodes, kg_edges

entity.merged, entity.merge_reverted     → project the papers that touch both entities again
relationship.reviewed                    → copy the new review status onto the edge

GET  /workspaces/{w}/graph/...           bounded traversal, citation walks, paths
POST /workspaces/{w}/projects/{p}/search  with use_graph: graph leads fused with hybrid search
```

Canonical records come first. A relationship or citation is written to its canonical table with its evidence; the graph is a projection of those tables, and nothing exists in the graph that cannot be traced back to a row there (invariant I7).

## 2. Components

| Layer | Module | Role |
|---|---|---|
| Domain | `domain/graph/models.py` | Relationship, citation and merge records; node and edge identifiers; the fingerprint; traversal limits and filters |
| Domain | `domain/graph/derivation.py` | Rules `relations-1`: relationships from one version's records |
| Domain | `domain/graph/references.py` | Reader `references-1`: reference entries, in-text citations, resolution |
| Domain | `domain/graph/linking.py` | Linker `graph-leads-1`: anchors a question names, citation direction, edge weights |
| Application | `application/graph/relations.py` | Deriving and writing relationships and citations for one version |
| Application | `application/graph/projection.py` | Projecting, rebuilding and checking the graph; outbox handlers |
| Application | `application/graph/service.py` | Queries, review, merge candidates, merges and their reversal |
| Application | `application/graph/retrieval.py` | Graph leads for configuration D |
| Infrastructure | `infrastructure/postgres/repositories/graph.py` | The graph port in PostgreSQL (ADR-008) |
| Entry points | `app/worker.py`, `app/cli.py`, `api/routes/graph.py` | Event handlers; `rebuild-graph`, `check-graph`; the API |

The application layer reaches the graph only through the `GraphRepository` port (ADR-005, ADR-009), so a graph engine can replace PostgreSQL without touching the services.

## 3. The graph model

**Nodes** stand for canonical records: `paper`, `paper_version`, `experiment`, `result` and `entity`. A node carries the canonical id, a label, the paper it belongs to (none for an entity) and a few display properties.

**Edges** are of two kinds.

| Kind | Predicates | Canonical source | Basis and review status |
|---|---|---|---|
| Statement | The ontology vocabulary (§4): `CITES`, `AUTHORED_BY`, `PROPOSES`, `USES_DATASET`, `MEASURED_WITH`, `COMPARES_AGAINST`, `REPORTS`, `INTRODUCES_DATASET`, `INTRODUCES_METRIC`, … | `relationship_id`, or `citation_id` for `CITES` | Copied from the record; disputed, inferred, machine-verified and human-verified edges stay distinct |
| Structural | `HAS_VERSION`, `HAS_EXPERIMENT`, `HAS_RESULT`, `RESULT_FOR`, `MENTIONS` | `record_type` and `record_id`: the paper version, experiment, result or entity mention the edge restates | None: a foreign key states nothing scientific |

A database check makes every edge name exactly one canonical source, and a structural edge its record type. Every edge also carries, in its qualifiers, up to ten evidence span ids: the cells of a result, the sentence that introduces a method, the sentences that cite a paper. They are a copy for traversal; the evidence links of the canonical record remain the authority.

There is no paper-to-paper "contradicts" predicate (I9), and `RELATED_TO` is never derived.

## 4. Deriving relationships (`relations-1`)

The rules read only what extraction already stored and verified, and they never call a model.

| Rule | Relationship | Basis | Evidence | Accepted on its own when |
|---|---|---|---|---|
| reports | paper_version `REPORTS` result | evidence | the result's evidence links, with their verification status | the result is accepted and one link passed the support check |
| measured_with | experiment `MEASURED_WITH` metric | evidence | the cells of the experiment's results under that metric | one of those results is accepted |
| compares_against | experiment `COMPARES_AGAINST` method or model | evidence | the baseline's result cells | never; only when the experiment also measures a method the paper introduces |
| uses_dataset | experiment `USES_DATASET` dataset | inference | context: mentions of the dataset | never; the rule and its inputs (the dataset condition and the entity it names) are recorded |
| introduces | paper `PROPOSES`, `INTRODUCES_DATASET`, `INTRODUCES_METRIC` entity | evidence | the sentence in which the paper introduces it | never |
| authored_by | paper `AUTHORED_BY` researcher | evidence when the name is printed on the title page, inference when it is only in the document metadata | the name on the title page | never |

A relationship is `machine_verified` only when it restates an item that is itself accepted, through a link that passed the support check; everything else is `proposed` and waits for a person, like the items it was read from. The derivation (`relations-1/<rule>`), the extraction run and the paper version are stored with every relationship.

Deriving is idempotent per extraction run. The audit trail records each derivation (`paper_version.related`), and a unique index on (run, rule, subject, object) makes a repeated write impossible. Authors become `researcher` entities, found by name before one is created.

## 5. Citations (`references-1`)

The reader finds the reference sections of the parse and splits them into entries in one of three layouts: bracketed labels (`[12] A. Author …`), numbered labels (`12. A. Author …`, which must count up, so `2023. Proceedings …` is not taken for entry 2023), and unlabelled author-year entries told apart by their hanging indent. From each entry it reads a DOI, an arXiv identifier and a year.

In the body it finds the sentences that cite each entry: numeric markers, including lists and ranges (`[2, 3]`, `[1–3]`), or, for author-year lists, `Author et al. (2023)` and `(Author and Other, 2023)`. Markers inside the reference list are not citations. At most 20 sentences are kept per entry. Superscript citation numbers, as in Nature-style papers, are not recognized yet (§14).

An entry is resolved to a paper of the workspace by DOI, then arXiv identifier, then by the paper's title appearing in the entry. A title must have at least 16 characters and three words, and when two titles of equal length both appear the entry stays unresolved. The resolution, and how it was made, is stored with the citation; the database refuses a resolved citation without it.

The reference entry and every citing sentence become evidence spans. When a paper arrives, earlier unresolved entries in other papers are tried against it, so the order of ingestion does not matter.

Citing sentences are why the graph helps retrieval: "We adopt the latent dynamics of [1]" never names the paper it builds on, so text search for that paper's name cannot find it.

## 6. The projection

| Property | How |
|---|---|
| Identifiers | A node id is a function of (projection version, type, canonical id); an edge id of (projection version, predicate, source, target, canonical source). Writing the same thing twice is a no-op |
| Incremental update | Per paper: its edges are replaced and its nodes upserted, then nodes left without edges are pruned (papers and versions are kept) |
| Rebuild | A new projection version is built from every canonical record, promoted to `current`, and the previous version is marked `stale` and its rows dropped, in one transaction |
| Concurrency | Every write to a workspace's graph holds a transaction advisory lock for that workspace |
| Fingerprint | A SHA-256 over what the graph says (node types, canonical ids, labels, properties; edge predicates, endpoints, sources, basis, status, qualifiers), independent of version and row ids |
| Check | The expected graph is built in memory from the canonical records and compared by fingerprint with what is stored; edges whose canonical source is missing, or whose basis or status differs from it, are listed as problems. Nothing is written |

The incremental path and the rebuild share the code that builds one paper, and the tests check that the graph after merges, reversals and reviews has the fingerprint a rebuild would give.

## 7. Entity resolution and merges

Entities are found by a comparison key (case and punctuation removed) when extraction stores them, so `World-Sim` and `WorldSim` are one entity from the start. What the key cannot decide is offered to a person: merge candidates are pairs of active entities of one type that share a name key or an alias, or where one is the acronym of the other (`FVD`, `Frechet Video Distance`). Nothing is merged automatically.

A merge (review permission, with a reason) marks the source entity `merged` with `merged_into_id` and records an `entity_merge_events` row. Nothing is deleted or rewritten: every reader, including extraction's entity lookup and the projection, follows the merge chain, so mentions and relationships of the source now meet at the target. Undoing it records a second event that names the first (`reverts_event_id`) and restores the source; a merge can be undone once, and only while the entity is still merged as recorded. The history of an entity lists both.

Both events are outbox events; the projector rebuilds the papers that touch either entity.

## 8. Review

A relationship moves through the review lifecycle of claims (ontology §5.2): a reviewer confirms (`human_verified`), disputes or rejects (both with a reason), or reopens it. Every decision is a `human_reviews` row and an audit event (`relationship.reviewed`); its outbox event updates the edge, so a filter on review status sees the decision.

## 9. Traversal

| Query | Bounds |
|---|---|
| Neighbourhood of a node | depth 1–3, at most 500 nodes and 2,000 edges; breadth-first, one indexed query per level; `truncated` when a bound cut it |
| Shortest paths between two nodes | depth 1–4, at most 20 paths, a budget of 2,000 edges; edges are followed in either direction |
| Citation walk of a paper | `cites` or `cited_by`, depth 1–3, at most 500 papers |
| Papers of an entity | the paper-scoped edges at the entity's node, grouped by paper, with their evidence |

Neighbourhoods, paths and the papers of an entity can be narrowed to some predicates, and neighbourhoods also to review statuses (statement edges only; structural edges have none and always pass). Every query can be limited to a project, which limits it to the project's papers: a node outside the project does not exist for a scoped request.

### 9.1 The scene: the graph shaped to be drawn (M9)

The research map ([ADR-028](../adr/0028-research-map-scene-read-model-and-engine.md)) reads the current build through `GET /graph/scene`, a read model computed per request from the projection (`app/domain/graph/scene.py`); nothing is stored.

- **Anchoring.** At `research` granularity (the default) papers and entities are their own anchors, and a paper version, experiment, result or claim is anchored to the paper node of its `paper_id` (a record whose paper is not in the build or scope is left out). At `records` granularity every node is its own anchor.
- **Folding.** Graph edges with the same anchored ends and predicate become one scene edge, so the structure inside a paper (`HAS_VERSION`, `HAS_EXPERIMENT`, `HAS_RESULT`, a paper's `REPORTS` of its own result) folds into loops, which are dropped, and a result's `MEASURED_WITH` a metric becomes its paper's edge to the metric. A scene edge has a stable id (UUID v5 of its ends and predicate), a `weight` (graph edges folded), an `evidence_count` (distinct spans: those the edges name, and a citation's reference entry), `review_statuses` (counts over statement edges; empty for structural ones) and up to 50 `graph_edge_ids`. Rejected statements are left out unless `include_rejected`. An entity left with no edge is not drawn.
- **Bounds.** `limit` 1–5,000 nodes (default 2,000). Above it, the best connected nodes are kept (degree, then papers first, then label) with the edges between them, `truncated` is set and `total_nodes`/`total_edges` describe the slice before the cut. `degree` always counts the whole scoped slice.
- **Focus.** `focus_node_id` with `depth` 1–3 keeps the nodes within that many hops of the focus node's anchor (edges followed either way), so a client can load a neighbourhood first and widen it; the anchored focus is returned and never cut by the limit. A node not in the build or outside the scope answers `404`.
- **Years and communities.** `year` is a paper's publication year; `first_year` is a paper's year, a record's paper's year, or the earliest year among the papers connected to an entity. `community_ids` are the memberships of a paper or entity in the current GraphRAG build, all levels, broadest first; the communities listed are those with a member in the scene, sized by those members, and `community_index_stale` says the graph changed after that build.

**Every line resolves to evidence.** `GET /graph/edges/evidence?edge_id=…` (1–100 graph edge ids, the `graph_edge_ids` of scene edges) returns each graph edge with its two nodes, its canonical source (relationship, citation or record) and up to 10 quotes: the span id, paper version, pages, kind and exact text (cut at 600 characters). Ids not in the current build or outside the caller's project come back in `missing`.

**The semantic map.** `GET /graph/scene/semantic` places papers by the mean dense vector of the chunks of each paper's latest version in the chunk index, reduced to three principal components and scaled to [-1, 1] per axis (`app/application/graph/semantic.py`, numpy). It reports the embedder, the share of variance each axis keeps and, when no map can be drawn (fewer than three papers with indexed text, or an unreachable index), why. **Nearness on this map is nearness of vectors, never a finding.** With the built-in hashing embedder the `basis` is `lexical`: papers are close because they share words, not meaning, and the map says so.

## 10. Graph retrieval (configuration D)

Search takes `use_graph`. The linker (`graph-leads-1`) finds the papers a question names (title, the name before the title's colon, identifiers) and the entities it names (name or alias, whole words; common words such as "model" never anchor alone; the longer of two overlapping names wins).

- A named paper is followed only when the question asks about citations. A citation word after the name asks what the paper cites ("Which works does WorldSim build on?"); before it, who cites the paper ("Which papers build on WorldSim?").
- A named entity is followed along its statement and mention edges, weighted by predicate (introduced by: 3; used, measured, compared, authored: 2; mentioned: 1).

Papers are ranked by how many anchors they connect to, then by weight; their evidence spans, in that order, are mapped to the chunks that hold them, and that list is fused with the hybrid ranking by reciprocal rank (k = 60). The answer is still built from passages of the papers, never from graph labels. A question that names nothing gets no leads and the same ranking as without the graph. What the graph contributed (anchors, papers, spans, chunks) is returned with the search and stored with the retrieval run.

Graph retrieval is **off by default**, as ADR-008 requires until the curated benchmark shows it helps (§13).

## 11. Tenant isolation

| Layer | Guarantee | Test |
|---|---|---|
| PostgreSQL | `kg_nodes`, `kg_edges`, `relationships`, `paper_citations` and the rest carry `tenant_id` and are under row-level security; composite foreign keys keep every reference inside one tenant and workspace | `test_another_tenant_cannot_reach_the_graph` |
| API | Scope comes from the principal and the path. Another tenant's workspace answers `404`, and its node and paper ids name nothing in the caller's own workspace | same |
| Project | A scoped query never returns a node or edge of a paper outside the project | `test_a_project_limits_what_the_graph_shows` |
| Scene | The scene, its edge evidence and the semantic map follow the same scope; another tenant's workspace answers `404` | `test_a_project_limits_the_scene_and_its_evidence`, `test_another_tenant_cannot_draw_the_graph` |
| Retrieval | Graph leads are limited to the papers the search may see before they are mapped to chunks | `test_graph_retrieval_reaches_citing_sentences_that_name_no_paper` |

## 12. API and commands

| Method and path | Purpose |
|---|---|
| `GET /workspaces/{w}/graph` | Current projection version, its versions and fingerprint, node and edge counts |
| `GET /workspaces/{w}/graph/nodes?q=&node_type=&entity_type=&project_id=` | Nodes to start from |
| `GET /workspaces/{w}/graph/nodes/{id}/neighborhood?depth=&max_nodes=&max_edges=&predicate=&review_status=&project_id=` | Bounded neighbourhood |
| `GET /workspaces/{w}/graph/paths?source=&target=&max_depth=&limit=&predicate=&project_id=` | Shortest paths |
| `GET /workspaces/{w}/papers/{id}/citation-graph?direction=cites\|cited_by&depth=&project_id=` | Citation walk |
| `GET /workspaces/{w}/entities/{id}/papers?predicate=&project_id=` | Papers of an entity, with evidence |
| `GET /workspaces/{w}/graph/scene?granularity=research\|records&include_rejected=&limit=&focus_node_id=&depth=&project_id=` | The graph shaped to be drawn (§9.1) |
| `GET /workspaces/{w}/graph/edges/evidence?edge_id=…&project_id=` | Graph edges with their nodes and quoted evidence (§9.1) |
| `GET /workspaces/{w}/graph/scene/semantic?project_id=` | Three coordinates per paper from its text vectors (§9.1) |
| `GET /workspaces/{w}/paper-versions/{v}/relationships`, `.../citations` | Canonical relationships and citations of a version |
| `GET /workspaces/{w}/relationships?review_status=&predicate=` | Relationships waiting for review, newest first (M8) |
| `GET /workspaces/{w}/relationships/{id}`, `POST .../review` | A relationship with its evidence; review it |
| `GET /workspaces/{w}/entity-merge-candidates`, `POST /entities/{id}/merge`, `POST /entity-merges/{id}/revert`, `GET /entities/{id}/history` | Entity resolution |

Relationships carry `subject_label` and `object_label`: the name of the entity, the title of the paper or version, or the label of the claim, experiment or result at each end, resolved in batches (M8).

Reads need read access to the workspace; reviews and merges need the review permission.

```bash
uv run python -m app.cli rebuild-graph --tenant-id … --workspace-id … [--derive]
uv run python -m app.cli check-graph --tenant-id … --workspace-id …
```

`rebuild-graph --derive` first derives relationships and citations for versions that have none, for papers ingested before the graph existed. `check-graph` prints the fingerprints, whether they match and the provenance problems. Neither needs the search index.

## 13. Evaluation

Configuration D is C with graph leads fused in; the retrieval comparison now runs A to D. The relational fixture (`backend/tests/data/graph_benchmark`) is six generated papers (WorldSim, DreamFlow, two papers that build on one of them, a survey that cites both, and one that cites neither) and five questions: three citation questions and two controls about one paper's own text. The citing sentences name the cited work only by number.

Measured on 2026-12-09 with the default (lexical) embedding, 5 questions:

| Configuration | Recall@10 | Recall@10, citation questions (n = 3) | MRR | nDCG@10 |
|---|---|---|---|---|
| A keyword | 0.40 | 0.00 | 0.30 | 0.33 |
| B dense | 0.40 | 0.00 | 0.25 | 0.29 |
| C hybrid | 0.40 | 0.00 | 0.27 | 0.30 |
| D hybrid + graph | **1.00** | **1.00** | **0.83** | **0.87** |

D − C: Recall@10 +0.60 (paired bootstrap 95% CI 0.20 to 1.00), MRR +0.57 (0.10 to 1.00). On every citation question D ranks a gold sentence first, and text search finds none.

The cost shows on lookup questions about a common metric. On "What FVD does WorldSim reach on Kinetics-600?" the leads for `FVD` and `Kinetics-600` bring in passages of other papers that mention FVD, and the gold sentence drops from rank 3 to rank 6. On the ten questions of the M4 fixture, asked of the same six-paper project, D keeps Recall@10 at 0.85 and MRR moves from 0.78 to 0.82, but Recall@5 falls from 0.85 to 0.70 (two questions lose rank, one gains).

**What this shows, and what it does not.** The fixture was written to contain the situation graph retrieval addresses, by one annotator, with synthetic papers of a few sentences. It shows that the mechanism works end to end and satisfies the ADR-008 criterion "D improves on C on a relational task" on a fixture. It does not show how often the situation occurs in real papers or how much D helps there, and the loss on lookup questions shows that D should not be used for every question. Graph retrieval therefore stays off by default until it is measured on the curated benchmark, and the next step is to use it only for questions the plan recognizes as relational.

Since M6 the router proposes graph retrieval for such questions only: citation questions about a named paper, and questions asking which papers connect to a named entity ([Retrieval](retrieval.md) §5.1, ADR-024). It runs when the deployment adds `graph` to `RESEARCH_ROUTED_PATHS` or the request requires it; configuration R measures it routed.

## 14. Limits of this milestone

| Limit | Consequence | Planned |
|---|---|---|
| Measured on a synthetic fixture only | Gains on real papers are unknown | Curated benchmark (Benchmark Specification §9) |
| Routing to graph retrieval is not enabled by default | The router proposes it only for relational questions (M6), but it runs only where `RESEARCH_ROUTED_PATHS` includes `graph` or the request requires it; `use_graph` still adds it to every question | Enable once configuration R beats C on relational questions of the curated benchmark without losing on lookups |
| Reference parsing is rule-based | Checked by hand on two real papers: Genie (author-year) gave 95 entries, one of them the page's running title, and 96 citing sentences for 64 entries; DreamerV3 gave all 66 numbered entries but **one** citing sentence, because it cites with superscript numbers, which the reader does not recognize. Unusual layouts and two-column reference lists read out of order are also missed | Superscript markers from the parser's font sizes; GROBID or a model-based reader behind the same output, measured on the benchmark |
| Resolution is within the workspace | A citation of a paper not in the workspace is kept unresolved; no external lookup | External metadata sources with the corpus registry |
| `uses_dataset` and metadata-only authors are inferences | They are never accepted without a person | Model-based support check for relationships |
| Merge candidates use names only | Two names for one method that share no alias or acronym are not suggested | Embedding-based candidates, still decided by a person |
| No centrality | Communities are built from the projection by the GraphRAG index (M6, [GraphRAG](graphrag.md)); no centrality or other whole-graph measures | Offline jobs when a use is shown (ADR-008) |
| Traversal runs in SQL | Deep or wide traversals are bounded rather than fast | ADR-009 measures when a graph engine is warranted |
