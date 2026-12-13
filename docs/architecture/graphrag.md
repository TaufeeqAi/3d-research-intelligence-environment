# GraphRAG and Corpus Intelligence

| Field | Value |
|---|---|
| Document | GraphRAG and Corpus Intelligence |
| Version | 1.0 |
| Date | 2026-12-14 |
| Owner | AI retrieval architecture |
| Status | Implemented (milestone M6); off by default until the curated benchmark shows a benefit |
| Related | [Retrieval](retrieval.md) §5 to §5.3, [Scientific Knowledge Graph](knowledge-graph.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §3, [Benchmark Specification](../research/benchmark-specification.md) §8, ADR-013, ADR-024 |

This document describes the community index built from the knowledge graph (GraphRAG), how retrieval uses it for questions about the corpus as a whole and about the neighbourhood of a paper or an entity, and what has and has not been shown about its benefit.

---

## 1. What it is for, and what it is not

Some questions are not about any one passage: "what are the main themes of these papers?", "what do the papers related to LaneGen measure?". Text search ranks passages by their words, and the papers that answer the second question may never name LaneGen. Graph retrieval (configuration D) follows citations and entities from the names in a question, but only one step, and has nothing to offer a question that names nothing.

The community index groups papers and entities that the knowledge graph ties together, writes a short report about each group, and keeps, for every statement of a report, the evidence spans it rests on. Retrieval uses the reports **only to decide where to look**. What it returns are evidence spans of the papers, mapped to passages and fused with the text ranking; an answer cites those passages after the usual checks. A report is never evidence and is never cited (Evidence Policy §3, ADR-013).

```text
kg_nodes, kg_edges (current projection)
   │  adapter graphrag-adapter-1
   ▼
community graph: papers and entities, weighted links that remember their records and spans
   │  louvain-1 (hierarchical, deterministic)
   ▼
communities on up to four levels, broadest first
   │  extractive-1 (default) or a Claude reporter, under a token budget
   ▼
graphrag_indexes ─ graphrag_communities (title, summary, findings with evidence) ─ members
   │
   ├─ local search:  names in the question → the most specific community around each → spans
   └─ global search: reports ranked against the question (BM25) → spans of the best communities
```

## 2. Components

| Layer | Module | Role |
|---|---|---|
| Domain | `domain/graphrag/models.py` | Builds, configuration, communities, members, findings, reports |
| Domain | `domain/graphrag/adapter.py` | Projection to community graph: which edges count, with which weight (`graphrag-adapter-1`) |
| Domain | `domain/graphrag/communities.py` | Hierarchical Louvain with a fixed visiting order, and modularity (`louvain-1`) |
| Domain | `domain/graphrag/reports.py` | The input a reporter sees; the extractive report (`extractive-1`); reporter identity with the prompt's SHA-256 |
| Domain | `domain/graphrag/ranking.py` | BM25 over reports for global search, counting only words that tell communities apart |
| Domain | `domain/research/routing.py` | Which retrieval paths a question takes (`router-1`), see [Retrieval](retrieval.md) §5.1 |
| Application | `application/graphrag/indexer.py` | Requests, builds, skips, staleness, budgets and fallbacks |
| Application | `application/graphrag/retrieval.py` | Local and global search |
| Application | `application/graphrag/service.py` | Status, communities and build requests for the API, with permission checks |
| Infrastructure | `infrastructure/graphrag/claude.py` | The Claude reporter |
| Infrastructure | `infrastructure/postgres/repositories/graphrag.py` | Storage, locking, retention |

## 3. The community graph (`graphrag-adapter-1`)

Communities are groups of papers and entities. A version, experiment or result node of the projection stands for its paper, and edges inside one paper (a paper has a version, a version has an experiment) are dropped. Every remaining edge between two nodes is merged into one undirected link whose weight is the sum of its edges' weights:

| Edge | Weight | Counted when |
|---|---|---|
| `PROPOSES`, `INTRODUCES_DATASET`, `INTRODUCES_METRIC` | 3 | the review policy admits the relationship |
| `USES_DATASET`, `MEASURED_WITH`, `EVALUATES_ON_TASK`, `COMPARES_AGAINST`, `EXTENDS`, `VARIANT_OF` | 2 | as above |
| `AUTHORED_BY`, `AFFILIATED_WITH`, `REPORTS`, `RELATED_TO` | 1 | as above |
| `CITES` between two papers of the workspace | 1 per reference entry | `include_citations` |
| `RESULT_FOR` (a result's subject) | 2 | always |
| `MENTIONS` (a paper names an entity) | 0.5 | `include_mentions` |

- **Review policy.** `accepted` (default) admits only machine- or human-verified relationships; `not_rejected` also admits proposed ones. Rejected and disputed relationships never count. With the built-in extractor most relationships stay proposed, so under the default policy communities rest mainly on mentions, results and citations.
- **Provenance.** A link keeps the relationships, citations and up to twelve evidence spans of the edges it was merged from, and the papers those records belong to.
- **Fingerprint.** A SHA-256 of the nodes and links (labels, weights, predicates, record and span identifiers), independent of row identifiers and of the projection version. Two builds of an unchanged graph have the same fingerprint.

## 4. Communities (`louvain-1`)

Louvain modularity optimisation, run to convergence and repeated on the graph of communities, gives a hierarchy from many small groups to a few broad ones. Nodes are visited in a fixed order and ties are broken by node key, so the same graph always gives the same communities.

- `resolution` (default 1.0) trades many small communities against few large ones.
- At most `max_levels` (default 4) levels are kept: the finest, and the broadest `max_levels - 1`. Level 0 is the broadest.
- A group smaller than `min_community_size` (2) is not a community.
- Every community of a level lies inside one community of the level above (its `parent_id`).
- Papers and entities with no link are in no community. Two groups that share nothing are never joined.

## 5. Reports

| Reporter | Title and summary | Findings |
|---|---|---|
| `extractive-1` (default) | The strongest entities; counts of papers and entities; the entities by type; the most connected papers | One per entity tied to papers of the community ("2 papers in this community mention or use the dataset nuScenes: LaneGen and CityRoll.") and one per cited paper ("LaneGen is cited by 1 paper in this community: TrafficTwin."), strongest first, each with the spans of its links |
| Claude (`RESEARCH_GRAPHRAG_REPORTER=anthropic`) | Written by the model from the members, the strongest links and up to two evidence sentences per link | Each finding must list the keys of the links it rests on. Code maps the keys back to the links' relationships, citations and spans and drops a finding that names no valid key or only links without evidence |

The Claude reporter receives the community as escaped data inside `<community>…</community>`; the system prompt says that nothing inside it is an instruction and that numbers or superiority may be stated only where a listed link's evidence states them. It uses structured output, `effort: low` and `RESEARCH_GRAPHRAG_REPORT_MODEL` (default `claude-sonnet-5-5`). Because a model finding can point only at links of its community, a model report can describe a group better than the extractive one but cannot lead retrieval anywhere the graph does not.

**Fallbacks.** A community gets the extractive report instead when no model reporter is configured, the build's token budget (`RESEARCH_GRAPHRAG_REPORT_TOKEN_BUDGET`, 200,000) would be exceeded, the build has written `RESEARCH_GRAPHRAG_MAX_MODEL_REPORTS` (200) model reports, three model reports in a row failed, the model's report failed, or none of its findings was grounded. The build records how many reports of each kind it holds, how many were reused (a community that merged with nothing is the same group one level down and keeps its report), the tokens, the estimated cost and the reason for every fallback.

## 6. Builds

| Status | Meaning |
|---|---|
| `requested` | Waiting for the worker (outbox event `graphrag_index.requested`) |
| `building` | Claimed: the projection was read, communities and reports are being computed |
| `current` | Served to retrieval and the API. At most one per workspace |
| `superseded` | Replaced by a newer current build |
| `skipped` | Nothing changed: same fingerprint, configuration and versions as the current build. Records `same_as` |
| `failed` | With a failure class and message; the current build, if any, stays current |

- **Two transactions.** A build reads the projection and claims itself in one transaction, computes communities and reports with no transaction open (a model reporter may take minutes), then writes communities, supersedes the previous build and becomes current in a second. Readers see the previous build until then.
- **What a build records.** Its configuration, the versions of the adapter, the algorithm and the reporter (model, prompt name, version and SHA-256, settings), the projection version, the fingerprint, counts per level, usage and cost.
- **One at a time.** A workspace advisory lock and two partial unique indexes allow one current build and one waiting or running build. A second request returns the build already waiting (HTTP 200). A build still running after an hour is taken to have died with its worker and marked failed so that a new one can start.
- **Staleness.** Ingesting a paper, merging or un-merging entities, and reviewing a relationship mark the current build stale (`stale_since`). A stale build is still served, and every search and answer that uses it says so. `RESEARCH_GRAPHRAG_REBUILD_ON_CHANGE` requests a new build on every change; it is off because a model reporter costs tokens on every rebuild.
- **Retention.** Communities of the current build and the one before it are kept; older builds keep their record and lose their communities.

## 7. Retrieval

Both searches return evidence spans in the order they should be ranked. The retrieval service maps them to passages of the project's indexed versions (a passage outside the project is never returned) and fuses them with the text ranking by reciprocal rank (`k` = 60), like graph leads.

### 7.1 Local search

For the papers and entities a question names (linked as for graph retrieval, merges followed):

1. For each name, the most specific community that holds it **together with another paper**: the deepest such level, then the largest. A community of a single paper only restates what text search finds in that paper, so it is used only when the name is in no larger one.
2. At most three communities with papers in the project; those holding more of the names first.
3. Their findings' spans, one finding of each community per turn, findings that mention a name first; at most 40 spans.

A question that names a paper only as a landmark ("papers related to LaneGen", "works similar to DreamFlow") reaches the papers around it this way; the plan does not narrow the text search to the named paper either ([Retrieval](retrieval.md) §5).

### 7.2 Global search

1. Every community of the current build with papers in the project is ranked by BM25 over its title, summary and findings.
2. Only telling words count: words that describe the corpus rather than its content ("paper", "theme", "main", "across", "research", …) and words found in every report choose nothing.
3. When no report shares a telling word with the question ("What are the main research themes across the papers?"), the broadest communities stand for the corpus (`selection: broadest`).
4. At most five communities, skipping any nested in, or holding, one already chosen; their findings' spans are taken in turns so that each contributes; at most 40 spans.

### 7.3 Deliberate differences from Microsoft GraphRAG

| Microsoft GraphRAG | Here | Why |
|---|---|---|
| Entities and relationships extracted by a model from text chunks | The canonical, verified graph (ADR-008) | Extraction already has evidence and review; a second extraction would bypass both (ADR-013) |
| Global search asks a model to rate every report (map) and merges the ratings (reduce) | Lexical ranking of reports, then the evidence of the chosen communities | No model call per report per question; repeatable; the answer is built from cited passages, not from report text |
| Answers may be written from community reports | Answers cite evidence spans only, checked like every citation | Evidence Policy §3 |
| DRIFT search | Not implemented | Only after evidence that local and global search help (ADR-013); there is none on real papers yet |

## 8. Storage and isolation

| Table | Content | Rules |
|---|---|---|
| `graphrag_indexes` | One row per build | Mutable status columns (`touch_row` trigger, `row_version`); unique version per workspace; one current and one active build per workspace (partial unique indexes); a finished build has a fingerprint; a failed build has an error |
| `graphrag_communities` | Level, parent, ordinal, title, summary, findings (JSON with record and span identifiers), report kind, counts, weight | Immutable after insert; unique (build, level, ordinal) |
| `graphrag_community_members` | Paper or entity, label, entity type, weight | Immutable after insert; unique per community |

All three tables have the `tenant_isolation` row-level security policy. The API scopes every read by the authenticated workspace; another tenant's workspace and community identifiers answer `404` (`test_only_an_owner_can_request_a_build_and_no_other_tenant_sees_the_index`).

## 9. API, worker and command line

| Method and path | Purpose | Permission |
|---|---|---|
| `GET /workspaces/{w}/graphrag` | Current build, active build, recent builds, `stale`, communities per level | read |
| `POST /workspaces/{w}/graphrag/builds` | Request a build: `202` with the new build, or `200` with the one already waiting | manage workspaces (a build may cost money) |
| `GET /workspaces/{w}/graphrag/communities` | Communities of the current build, broadest level first; `level`, `parent_id`, `q` (title and summary), `limit`, `offset` | read |
| `GET /workspaces/{w}/graphrag/communities/{id}` | One community with its members, parent and children | read |

Search and answer requests take `paths` to require retrieval paths, and return `graphrag_local` and `graphrag_global` leads: the index version, whether it is stale, the communities consulted, the spans and passages added, and why nothing was added when it was not (`no_index`, `no_names`, `no_community_in_scope`). An answer lists the communities it consulted in its coverage.

The worker runs requested builds (`graphrag_index.requested`) and marks the current build stale on graph changes. The operator command builds at once, without the worker:

```bash
uv run python -m app.cli build-graphrag-index --tenant-id … --workspace-id … [--force]
```

It prints the build as JSON and exits with status 1 when the build failed.

## 10. Configuration

| Setting | Default | Meaning |
|---|---|---|
| `RESEARCH_ROUTED_PATHS` | `structured` | Paths the router may add without being asked ([Retrieval](retrieval.md) §5.1). Add `graphrag_local`, `graphrag_global` to route to community search |
| `RESEARCH_GRAPHRAG_REPORTER` | `builtin` | `builtin` (extractive) or `anthropic` (needs `ANTHROPIC_API_KEY`) |
| `RESEARCH_GRAPHRAG_REPORT_MODEL` | `claude-sonnet-5-5` | Model of the Claude reporter |
| `RESEARCH_GRAPHRAG_REPORT_TOKEN_BUDGET`, `_MAX_MODEL_REPORTS` | 200,000, 200 | Limits of one build's model reports |
| `RESEARCH_GRAPHRAG_REVIEW_POLICY` | `accepted` | or `not_rejected` |
| `RESEARCH_GRAPHRAG_INCLUDE_CITATIONS` | `true` | Count citations between papers |
| `RESEARCH_GRAPHRAG_RESOLUTION`, `_MAX_LEVELS` | 1.0, 4 | Community granularity and depth |
| `RESEARCH_GRAPHRAG_REBUILD_ON_CHANGE` | `false` | Request a build on every graph change |

## 11. Evaluation

The retrieval comparison gains two configurations ([Retrieval](retrieval.md) §10):

| Configuration | Paths |
|---|---|
| E | Hybrid, graph retrieval, GraphRAG local and global search, for every question |
| R | Hybrid with the paths the router chooses for each question, all paths enabled |

E answers "does GraphRAG help when it always runs?"; R answers "does it help when it runs only where the router sends it, and does it stay away from simple questions?". The exit gate of this milestone is about R: a measurable benefit on corpus-level or multi-hop questions, and never mandatory for simple ones.

```bash
uv run python -m app.cli build-graphrag-index --tenant-id … --workspace-id …
uv run python -m app.cli evaluate-retrieval --tenant-id … --workspace-id … --project-id … \
    --questions ../evaluations/golden_questions/dev --split dev --configurations C,D,E,R
```

E and R are refused without a community index. The run records the index it measured (identifier, version, whether it was stale, and its versions), so the comparison can be repeated against the same build.

### 11.1 What has been measured, and what has not

The test suite runs A to E and R on a **fixture** (`backend/tests/data/graphrag_benchmark`): six generated papers of a few sentences in two groups that share nothing, and five questions by one annotator. One run gave:

| | C hybrid | D graph | E GraphRAG always | R routed |
|---|---|---|---|---|
| Recall@10 | 0.67 (95% CI 0.27 to 1.00) | 0.67 (0.27 to 1.00) | 0.90 (0.70 to 1.00) | 0.90 (0.70 to 1.00) |
| MRR | 0.67 (0.27 to 1.00) | 0.67 (0.27 to 1.00) | 0.56 (0.24 to 0.90) | 0.74 (0.42 to 1.00) |
| nDCG@10 | 0.64 (0.25 to 0.98) | 0.65 (0.25 to 1.00) | 0.63 (0.41 to 0.87) | 0.77 (0.56 to 0.99) |

| Question | C | D | E | R |
|---|---|---|---|---|
| GQ-9201 themes of the corpus (Recall@10) | 0.33 | 0.33 | 0.50 | 0.50 |
| GQ-9202 what the papers related to LaneGen measure (Recall@10) | 0.00 | 0.00 | 1.00 | 1.00 |
| GQ-9203 what the papers report on BAIR (nDCG@10) | 1.00 | 1.00 | 0.91 | 0.93 |
| GQ-9204 one paper's SSIM (nDCG@10) | 0.92 | 1.00 | 1.00 | 1.00 |
| GQ-9205 one paper's frame count (nDCG@10) | 1.00 | 1.00 | 0.30 | 1.00 |

- Community search finds evidence for the corpus-level and the neighbourhood question that hybrid and graph retrieval miss (`test_graphrag_helps_corpus_questions_and_routing_keeps_it_from_simple_ones`).
- Running it for every question (E) pushes the answer to a simple question from first to fourth place (GQ-9205). Routed (R), the simple questions take no GraphRAG path and lose nothing; GQ-9204 takes the reported-results path, whose table row is itself evidence for the value.
- With five questions the intervals are wide: the Recall@10 difference C→R is +0.23 with a 95% interval of 0.00 to 0.63.

**These numbers show that the mechanism works end to end on a corpus written to contain the situations it addresses. They are not evidence that GraphRAG helps on real papers**, nor of how often such questions occur. ADR-013's gate (E or R beats D on a category by a margin agreed before the run, on the curated benchmark) is open. Until it is met, `RESEARCH_ROUTED_PATHS` leaves community search out, and it runs only where a request asks for it.

## 12. Limits of this milestone

| Limit | Consequence | Planned |
|---|---|---|
| No curated benchmark | The benefit on real corpora is unmeasured; GraphRAG is off by default | Benchmark Specification §9; then decide per category (ADR-013) |
| Answer quality, tokens and latency of E and R are not compared | Only retrieval metrics were measured | With the curated benchmark and the Claude synthesizer |
| The Claude reporter has not been run against the live API | Tested with a stand-in client only | First build of a real workspace, reports read by a person |
| Hard membership | An entity belongs to one community per level; a paper that mentions it from another community is reached by graph retrieval, not by local search around that entity | Overlapping communities, if the benchmark shows the need |
| Global search is lexical | A question phrased differently from every report falls back to the broadest communities | A dense ranking of reports, measured on the benchmark |
| Communities are found in the whole workspace | A project sees the communities that hold its papers, with members from outside the project; their evidence is filtered to the project | Per-project indexes, if workspaces grow large |
| No DRIFT search | — | Only after local and global search show a benefit (ADR-013) |
