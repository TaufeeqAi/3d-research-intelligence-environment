# Retrieval and Baseline Question Answering

| Field | Value |
|---|---|
| Document | Retrieval and Baseline Question Answering |
| Version | 1.2 |
| Date | 2026-12-14 |
| Owner | AI and evaluation |
| Status | Implemented (milestone M4; routing and reported results M6; counter-evidence M7) |
| Related | [Ingestion and Extraction](ingestion.md), [Canonical Data Platform](data-platform.md), [Scientific Knowledge Graph](knowledge-graph.md), [GraphRAG and Corpus Intelligence](graphrag.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §4, §6, §7, [Domain Specification](../research/domain-specification.md) §6, [Metric Definitions](../research/metric-definitions.md) §6, [Benchmark Specification](../research/benchmark-specification.md) §8, [Research Intelligence](research-intelligence.md) §4, ADR-007, ADR-013, ADR-018, ADR-022, ADR-024, ADR-025 |

This document describes the search index and the baseline of workflow B: how a question about a project's papers is turned into retrieved passages, and how an answer is built whose every statement cites a place in a paper that can be opened and checked. Since M6 a question may also reach evidence through the reported results, the knowledge graph and the GraphRAG community index, chosen per question by rules (§5.1); every path ends in passages of the papers, checked the same way.

---

## 1. The path of a question

```text
paper_version.ingested (outbox)          worker → IndexingService
  parse output → chunks (PostgreSQL)  →  embed + BM25 weights  →  points (Qdrant)

POST /workspaces/{w}/projects/{p}/research-runs          (one request)
  plan       which papers the question names, its parts, the retrieval mode      rules
  route      which paths besides text: reported results, graph, GraphRAG         rules (router-1)
  retrieve   per part: dense + sparse search, fused; filtered to tenant,
             workspace and the project's papers; parts fused by rank             Qdrant
  paths      evidence spans of the other paths, mapped to chunks, fused by rank  PostgreSQL
  read       chunk text by identifier, under row-level security; duplicates out  PostgreSQL
  draft      statements, each with quotations from named passages                synthesizer
  check      V1 quotation found inside its passage → span; R1–R4 locator rules;
             V2 numbers; V3 support check when the statement is not a quotation  code (+ verifier)
  counter    per supported statement: passages of the same papers that might
             contradict or qualify it, the cited ones excluded; quotes located   judge + code
  answer     supported statements with numbered citations; the rest under
             `unsupported` with reasons; the reported results the question is about,
             with conditions and comparability; what was searched, by which paths
             and why; the counter-evidence found, or none found in the searched
             scope; run stored
```

Search alone (`POST .../search`) is the steps up to `read`.

## 2. Components

| Layer | Module | Role |
|---|---|---|
| Domain | `domain/retrieval/chunking.py` | Cutting a parsed document into text and table chunks |
| Domain | `domain/retrieval/lexical.py` | Terms, term hashes and BM25 weights |
| Domain | `domain/retrieval/models.py` | Chunk and point identifiers, embedding identity, collection name, index scope |
| Domain | `domain/research/planning.py` | Rule-based query plan |
| Domain | `domain/research/routing.py` | Which retrieval paths a question takes, and why (`router-1`) |
| Domain | `domain/research/structured.py` | Choosing and comparing the reported results a question is about (`structured-1`) |
| Domain | `domain/research/validation.py` | Table-row matching, verbatim test |
| Domain | `domain/documents/locate.py`, `sentences.py` | Locating a quotation inside one passage; sentence boundaries |
| Domain | `domain/evaluation/` | Gold question model, retrieval metrics |
| Application | `application/retrieval/indexing.py` | Building, reconciling and rebuilding the index |
| Application | `application/retrieval/service.py` | Corpus of a project, routing, retrieval, fusion of the paths, deduplication, search runs |
| Application | `application/retrieval/linking.py` | The papers and entities a question names, looked up once for all paths |
| Application | `application/graph/retrieval.py`, `application/graphrag/retrieval.py` | Graph leads (M5); GraphRAG local and global search (M6) |
| Application | `application/research/service.py` | The answering pipeline (ADR-022) |
| Application | `application/evaluation/retrieval.py` | The retrieval comparison, configurations A to E and R |
| Infrastructure | `infrastructure/retrieval/qdrant.py` | The chunk index: named dense and sparse vectors, hybrid query, scoped filters |
| Infrastructure | `infrastructure/retrieval/embedding.py` | Feature-hashing embedding (default); HTTP embedding service |
| Infrastructure | `infrastructure/retrieval/rerank.py` | Optional lexical reranker |
| Infrastructure | `infrastructure/synthesis/extractive.py` | Synthesizer that answers only in quotations (default) |
| Infrastructure | `infrastructure/synthesis/claude.py` | Claude synthesizer with structured output |
| Entry points | `app/worker.py`, `app/cli.py` | Index on ingestion; `reindex` and `evaluate-retrieval` commands |

## 3. Chunks

A chunk is a retrieval unit cut from one parse run. Chunks are stored in PostgreSQL (`document_chunks`), because they are what a search result shows and what a quotation is checked against.

| Kind | How it is cut |
|---|---|
| `text` | An exact slice of the parse output: `document.text[char_start:char_end]`. Never crosses a section boundary. Sentences are packed up to about 1,200 characters; consecutive chunks of a section share their last sentences (up to 240 characters). A unit without sentence ends is cut at whitespace at 1,800 characters. The heading line is kept as metadata (`heading_text`, `section_kind`), not as content. |
| `table` | One table: its caption, then one line per data row, with the column headers written next to the values (`WorldSim \| FVD: 94.1 \| PSNR: 26.3`). A table too large for one chunk is split by rows; each part repeats the caption. |

- **Not indexed:** reference lists and acknowledgements, and fragments with fewer than 20 letters or digits. Figures have no chunk of their own; their captions are part of the running text.
- **Why exact slices:** anything quoted from a text chunk exists at known offsets in the paper, so it can be located again without guessing (locator rule R3).
- **Why tables are rewritten:** the text layer of a table is a column of loose numbers that no question matches. A row with its headers can be read, and found, alone.
- **Identity:** `chunk id = uuid5(parse run, chunker version, ordinal)`. The chunker version contains its settings (`section-sentence-1:1200:1800:240`). Chunking the same parse again gives the same chunks.
- What is embedded is the section heading followed by the chunk text, so a short chunk carries its context. The stored text is unchanged.

## 4. The index

One Qdrant collection per embedding identity and sparse encoding: `{prefix}_chunks_{hash}`. Vectors of different models are never mixed in one search (ADR-007).

| | |
|---|---|
| Point id | `uuid5(chunk id, embedding identity)` |
| Vectors | `dense` (cosine) and `sparse` (BM25 term weights; the engine applies the IDF) |
| Payload | `chunk_id`, `tenant_id`, `workspace_id`, `paper_id`, `paper_version_id`, `parse_run_id`, `page_start`, `page_end`, `section_kind`, `chunk_type`, `embedding_model`, `content_hash`, `chunker_version`, `projection_version` |
| Payload indexes | `tenant_id` (tenant index), `workspace_id`, `paper_id`, `paper_version_id`, `parse_run_id` |

**The payload holds no text.** A point says which chunk it stands for; the text is read from PostgreSQL in the caller's tenant-scoped transaction. A point that should not be visible resolves to nothing and is dropped.

### 4.1 Keyword side

Terms are lowercased words after Unicode folding, without a short stopword list, with a conservative plural stemmer (`models` → `model`, `reaches` → `reach`). A hyphenated name contributes its parts and its joined form, so `Kinetics-600`, `Kinetics 600` and `Kinetics600` share terms. A term is identified by a 32-bit hash, so no vocabulary file has to be kept in step with the index. Weights are BM25 (`k1` 1.2, `b` 0.75) with a fixed average length, so a chunk's vector does not depend on the rest of the corpus.

### 4.2 Dense side

| Embedder | What it is |
|---|---|
| `hashing` (default) | Words, adjacent word pairs and character trigrams hashed into 384 signed dimensions. No model, no network, deterministic. **It measures lexical overlap, with some tolerance for spelling variants. It is not a semantic model**: it does not know that "expensive" and "cost" are related. It exists so the system runs and is tested without a provider, and it is the dense baseline that a real model has to beat. |
| `http` | Any service with the common `POST /embeddings` contract. Document text is sent to that service, so pointing it at a third party is a data-governance decision. |

Changing the embedder, its model, version or dimensions changes the collection name. The old collection is left in place; `reindex` fills the new one.

### 4.3 How the index is written

- The worker delivers `paper_version.ingested` to `IndexingService.handle_ingested` (ADR-018). The ingestion job's INDEXING stage completes when that event has been delivered.
- Order of writes: chunks are committed to PostgreSQL, then their points are written. If the second step fails, the event is delivered again, finds the chunks and writes the missing points.
- Idempotent: only points that are missing are written. Chunks and points of an earlier parse of the same paper version are removed.
- `projection_versions` records each build of the index for a workspace with the versions that decide its content. A rebuild creates a new version and marks the previous one stale.

```bash
uv run python -m app.cli reindex --tenant-id … --workspace-id …            # add what is missing, remove orphans
uv run python -m app.cli reindex --tenant-id … --workspace-id … --rebuild  # write every point again
```

`GET /workspaces/{w}/search-index` reports chunks, points, missing points and orphan points.

## 5. Retrieval

1. **Corpus.** A project's corpus is the papers selected into it (`project_papers`). The corpus snapshot identifier is a hash of the collection and the indexed parse runs; two answers with the same snapshot were given over the same index content.
2. **Plan** (`rules-2`). Made from the question and the titles and identifiers of the papers in scope, never from document content:
   - a paper is *mentioned* when the question contains its title, the name before the title's colon (`WorldSim` in `WorldSim: Latent Video World Models`), or one of its identifiers;
   - one mentioned paper: every part of the question is searched in that paper only;
   - a paper named as a landmark ("papers related to WorldSim", "works similar to DreamFlow") narrows nothing: the question is about the papers around it, and the whole project is searched;
   - several: one search per mentioned paper and one over all of them, so a paper with fewer matching passages still contributes its best;
   - none: the whole project is searched;
   - a question with several parts (`…? …`, `; `, `and how …`) is searched part by part, at most six;
   - a quoted phrase asks for keyword search. A `mode` in the request overrides the plan.
3. **Route** (`router-1`, §5.1). Chooses which paths besides text search run for this question.
4. **Search.** Per sub-query, the index is asked for 50 candidates, in the chosen mode:

   | Mode | Query |
   |---|---|
   | `keyword` | sparse vector only |
   | `dense` | dense vector only |
   | `hybrid` (default) | both as prefetches, fused in the engine by reciprocal rank fusion |

   Every filter contains the tenant and the workspace of the authenticated caller and the allowed papers. `paper_ids` in a request narrows the search to some of the project's papers; naming a paper outside the project is refused.
5. **Fuse.** With several sub-queries, results are fused by reciprocal rank (`k` = 60).
6. **Other paths.** Each path that runs returns evidence spans: the reported results (§5.2), graph leads ([Scientific Knowledge Graph](knowledge-graph.md) §10), and GraphRAG local or global search ([GraphRAG](graphrag.md) §7). The spans are mapped to the chunks that hold them, and each path's chunks are fused with the text ranking by reciprocal rank. A chunk reached only by another path must belong to a paper version in scope; a community may reach beyond the project, and its evidence there is dropped.
7. **Read and deduplicate.** Chunks are read from PostgreSQL. A chunk with the same normalized text as a better-ranked one, or overlapping it by more than half, is dropped.
8. **Rerank** (optional, off by default). `lexical` reorders by coverage of the question's terms. Whether a reranker helps is decided by the benchmark, not assumed.

Every search through the API is stored in `retrieval_runs` with the query, the plan, the routing, what each path found, the ranked chunk identifiers and the versions used.

### 5.1 Routing between paths

Text search runs for every question. The other paths are proposed by rules over the question, its plan and the names linked in it (ADR-024). The router never sees document content.

| Path | Proposed when the question … | Recorded reason, for example |
|---|---|---|
| `structured` | names a metric; or asks for a comparison; or asks about results (`score`, `best`, `how well`, …) and names a dataset, benchmark, task or paper | "names the metric FVD" |
| `graph` | asks about the citations of a named paper; or asks which papers connect to a named entity, and is not about one paper's own content | "asks which papers connect to nuScenes" |
| `graphrag_local` | is not about one paper's own content, and names a paper only as a landmark ("papers related to LaneGen"), or names entities and asks what the papers say about them | "asks about the papers around a named paper" |
| `graphrag_global` | asks about the corpus as a whole (themes, trends, overview, across the papers, …) and names no paper | "asks about the papers as a whole" |

- **What runs:** text, every path the request requires (`paths`), and every proposed path the deployment enables (`RESEARCH_ROUTED_PATHS`, default `structured`). A request with `paths` runs exactly those paths besides text.
- **What is recorded:** the paths that ran with their reasons (a required path that the rules did not propose shows "required by the request"), the paths the rules proposed whether or not they ran, and what was required and enabled. An evaluation can therefore see what routing would add before a path is enabled.
- **The guarantee:** a question about one paper's own content never takes a graph or GraphRAG path, so GraphRAG cannot become mandatory for a simple question (ADR-013).
- Names are looked up once per question (`application/retrieval/linking.py`): papers in scope by title, short name or identifier; entities of the workspace by name or alias, followed through merges. They are looked up only when a path other than text may run.

### 5.2 Reported results (structured retrieval)

The results extracted from the papers (M3) say which number was reported, for which method, under which conditions. The structured path (`structured-1`) chooses the rows a question is about and compares them by code; no model decides anything here.

1. **Rows:** the reported results of the latest version of each paper in scope. Evidence links whose verification failed are left out. Metrics and methods are followed through entity merges.
2. **Narrowing:** to the papers the question names, if any; then to the results measured on the datasets, benchmarks or tasks it names, when the results record them (when none does, the rows are kept and the names are reported under `settings_not_recorded`); then, when no metric is named, to the results of the methods or models it names.
3. **Metric:** the metrics the question names (at most two), or else the metric most reported among the narrowed rows. A question that names none of metric, setting or method selects nothing (`skipped: no_metric_or_setting_named`); a named metric that no paper in scope reports gives `named_metric_not_reported`.
4. **Comparison:** per metric, rows best first by the metric's direction, numbers before values that are not numbers, at most 20 (`truncated` says when more exist). The best numeric row is the reference; every other row carries its comparability with it, computed by the comparability rules (Domain Specification §6): which conditions match, which differ, which are unknown.
5. **Evidence:** the rows' evidence spans are mapped to chunks and fused with the text ranking (step 6), so the passage that holds a reported number is retrieved with it.

### 5.3 Results in the answer (requirement C3)

- An answer whose structured path ran carries `comparisons`: the rows of §5.2 with value, unit, method, conditions, review status, whether the conditions were accepted, the evidence spans, the reference flag and the comparability.
- A statement is linked to a row (`results` on the statement) when it states the row's value **and** cites a passage that holds the row's evidence. Both are needed: two papers may report the same number, and a statement may cite a table without stating any of its values.
- The reader sees a reported number with its conditions and its comparability, never the number alone. The rows are records of the papers' claims, not new evidence: the citation rules of §6 apply to statements unchanged.

## 6. Answering

The pipeline and its limits are in ADR-022. What decides whether a statement is shown as supported:

| Check | Rule | On failure |
|---|---|---|
| Citation exists | A statement names at least one retrieved passage and quotes from it (C1) | `no_valid_citation` |
| V1 | The quotation is found **inside the passage it names**, after the normalization of the policy §6.1. For a table passage, the quotation must reproduce whole rows | `no_valid_citation`, with the reason per citation (`quote_not_in_passage`, `quote_not_in_table`, `unknown_passage`) |
| Locator | The resulting span passes rules R1 to R4: the stored file still hashes to its checksum, the page exists, the text at the offsets or cells equals the span, the boxes lie on the page (C3) | `no_valid_citation` |
| V2 | Every number in the statement is printed in its quotations (C5) | `number_not_in_evidence` |
| Support | If the statement is one of its quotations, or exactly a quoted table row, nothing more is needed. Otherwise an independent check must judge that the quotations support it (V3, C4) | `support_not_checked` when no verifier is configured, `not_supported` when it says no |

- A supported statement carries its basis: `verbatim`, `table_row` or `support_check`.
- Citations point to `source_spans`. A place that was cited before keeps its span; citing it again adds no row. Each citation records the outcome of every layer and is stored in `research_run_citations`.
- The answer's status is `answered`, `partially_answered` (the synthesizer said what is missing) or `insufficient_evidence` (no statement survived; rule C6). It always states what was searched: papers in scope, papers indexed, the queries, the retrieval mode and the known limits of the search.
- Each citation shows the paper's retraction status (policy §8).
- Finished runs and their citations cannot be changed or deleted (database triggers), except with their whole project, workspace or tenant ([Data lifecycle](data-lifecycle.md)).
- Since M7 every answer carries a `counterevidence` section (Evidence Policy rule C7): for each supported statement, the passages of the same papers that a judge found might contradict or qualify it, with their located quotes, or "None found in the searched scope." The cited passages are excluded. A failed search is reported as `failed` and never fails the answer; without a judge (`RESEARCH_COUNTEREVIDENCE=none`) the section says `not_run`, and the coverage limitations say which. How the judges decide is in [Research Intelligence](research-intelligence.md) §4.

| Synthesizer | Use | Support check |
|---|---|---|
| `builtin` (default) | Answers only in quotations: the sentences and table rows of the retrieved passages that share the most terms with the question, rare terms counting more. A sentence is read in its place: its section heading, its table's caption and the name its paper goes by count as terms it is about. It writes nothing of its own, needs no model, and does not reason, combine facts or resolve what "it" refers to. When nothing matches well enough it says so. | Not needed: a quotation supports itself |
| `anthropic` | Claude (`RESEARCH_SYNTHESIS_MODEL`, default `claude-opus-5-5`) with structured output: statements with quotations, `insufficient` and a note. Passages are sent as escaped data in a delimited block; no tools | A separate Claude call (`RESEARCH_VERIFICATION_MODEL`) |

A run over the token budget (`RESEARCH_RESEARCH_TOKEN_BUDGET`) fails with `budget_exceeded` before a model is called. A provider failure leaves a `failed` run with its failure class.

## 7. Tenant isolation

| Layer | Guarantee | Test |
|---|---|---|
| Index adapter | Every search, listing and deletion is built from an `IndexScope`; the filter always contains tenant and workspace. An identifier alone never deletes a point. The deletion of a workspace or tenant ([Data lifecycle](data-lifecycle.md)) filters by tenant always, and by workspace unless the tenant goes | `test_every_call_is_confined_to_its_tenant_and_workspace` |
| API | Scope comes from the authenticated principal and the path, never from the request body. Another tenant's workspace, project and runs answer `404` | `test_search_and_answers_stay_inside_the_tenant` |
| PostgreSQL | Chunk text is read under row-level security. A point in the caller's scope that names another tenant's chunk resolves to nothing | `test_a_point_that_names_a_foreign_chunk_shows_nothing` |
| Project | Only the project's papers are searched; `paper_ids` cannot widen the search | `test_search_never_leaves_the_project` |

## 8. API

| Method and path | Purpose |
|---|---|
| `POST /workspaces/{w}/projects/{p}/search` | Ranked passages for a query (`query`, optional `mode`, `top_k`, `paper_ids`, `paths`), with the plan, the routing, what was searched, and what each path found (`structured`, `graph`, `graphrag_local`, `graphrag_global`) |
| `POST /workspaces/{w}/projects/{p}/research-runs` | Answer a question (`question`, optional `mode`, `top_k`, `paper_ids`, `paths`); returns the stored run with the answer, its citations, what was refused, the reported results it is about (`comparisons`), and in its coverage the paths that ran with their reasons and the communities consulted |
| `POST /workspaces/{w}/projects/{p}/research-runs/stream` | The same, reporting each stage as a server-sent event (`started`, `retrieved`, `drafted`, `checked`, `counterevidence`, then `completed` with the run or `error` with a problem); the run is stored even if the client leaves (M8, ADR-022 amendment) |
| `GET /workspaces/{w}/projects/{p}/research-runs[/{id}]` | Stored runs, as they were given |
| `GET /workspaces/{w}/search-index` | Whether the index holds a point for every chunk, and no more |
| `GET /workspaces/{w}/spans/{id}/resolution` | Check a cited span against the paper again (M3) |

`paths` lists retrieval paths to run besides text (`structured`, `graph`, `graphrag_local`, `graphrag_global`); without it the router chooses among the enabled paths (§5.1). `use_graph` on search is kept for configuration D and is the same as requiring `graph`.

Asking and searching need read access to the workspace. When the index cannot be reached the API answers `503` (`dependency_unavailable`) and the readiness check `search_index` fails.

## 9. Configuration

| Setting | Default | Meaning |
|---|---|---|
| `RESEARCH_VECTOR_BACKEND` | `qdrant` | `memory` keeps the index inside the process (tests only; not allowed in staging or production) |
| `RESEARCH_QDRANT_URL`, `RESEARCH_QDRANT_API_KEY`, `RESEARCH_QDRANT_TIMEOUT_SECONDS` | `http://127.0.0.1:6333`, none, 60 | The index server |
| `RESEARCH_INDEX_PREFIX` | `research` | Prefix of collection names |
| `RESEARCH_EMBEDDER` | `hashing` | or `http`, with `RESEARCH_EMBEDDING_URL`, `_MODEL`, `_MODEL_VERSION`, `_DIMENSIONS`, `_API_KEY`, `_SEND_DIMENSIONS` |
| `RESEARCH_RETRIEVAL_MODE` | `hybrid` | Default mode when neither the request nor the plan chooses |
| `RESEARCH_RETRIEVAL_TOP_K`, `RESEARCH_RETRIEVAL_CANDIDATES` | 10, 50 | Passages returned; candidates per search |
| `RESEARCH_RERANKER` | `none` | or `lexical` |
| `RESEARCH_ROUTED_PATHS` | `structured` | Comma-separated paths the router may add without being asked: `structured`, `graph`, `graphrag_local`, `graphrag_global` (§5.1). Graph and GraphRAG paths stay out until the benchmark shows they help |
| `RESEARCH_SYNTHESIZER` | `builtin` | or `anthropic` (needs `RESEARCH_ANTHROPIC_API_KEY`) |
| `RESEARCH_RESEARCH_TOP_K`, `_MAX_STATEMENTS`, `_TOKEN_BUDGET` | 8, 6, 60,000 | Limits of one answer |
| `RESEARCH_COUNTEREVIDENCE`, `_MODEL`, `_TOP_K`, `_MAX_FINDINGS` | `builtin`, `claude-opus-5-5`, 8, 3 | The counter-evidence judge (`builtin`, `anthropic` or `none`), and passages read and findings kept per statement ([Research Intelligence](research-intelligence.md) §9) |

## 10. Evaluation

The retrieval comparison of the Benchmark Specification §8 runs these configurations on gold questions, through the same retrieval code as a user's search, with the question as written (no plan, no reranker) so that only the configuration differs:

| Configuration | Paths |
|---|---|
| A | Keyword |
| B | Dense |
| C | Hybrid |
| D | Hybrid with graph leads (M5) |
| E | Hybrid with graph leads and GraphRAG local and global search, for every question (M6) |
| R | Hybrid with the paths the router chooses for each question, all paths enabled (M6) |

```bash
uv run python -m app.cli evaluate-retrieval --tenant-id … --workspace-id … --project-id … \
    --questions ../evaluations/golden_questions/dev --split dev --output report.json \
    [--configurations A,B,C,D,E,R]
```

- **Configurations:** A to D by default. E and R need a community index of the workspace (`build-graphrag-index`); a run that asks for them without one is refused, because it would measure something else. The run records the index it used (identifier, version, whether it was stale, and the versions of adapter, algorithm and reporter) under `inputs.graphrag_index`.
- **Paths per configuration:** the report counts how many questions each path ran for (`paths_run`), so routing is part of what is measured.

- **Input:** question files that follow `evaluations/golden_questions/question.schema.json`. Gold paper versions are matched to stored versions by the SHA-256 of the file.
- **Alignment:** each gold span is placed in the parse run the chunks were cut from: text spans by locating `exact_text`, table spans by their table label. A span that cannot be placed, or whose paper is not in the project, is listed in the report and **counts as missed**.
- **Metrics** (Metric Definitions §6): Recall@1, 3, 5, 10; Precision@5, 10; MRR; nDCG@10; counter-evidence recall@10. Each with a bootstrap 95% confidence interval over questions (1,000 resamples, seeded), overall and per category and difficulty tag. Configurations are compared pairwise by question.
- **Span hit:** a chunk hits a gold span when it is from the same paper version and holds at least half of the span's characters; a span split over chunks is hit when they hold half together within the top k. For a table span the characters are those of its values, and a chunk of that table holds a value when it prints it. In nDCG a span earns its gain once.
- **Stored:** every run is an `evaluation_runs` row with configurations, question identifiers, versions and the full report, including per-question rows and latency (p50, p95).

### 10.1 What has been measured, and what has not

The test suite runs the comparison on a **fixture**: two generated papers of a few sentences and eleven questions by one annotator (`backend/tests/data/retrieval_benchmark`). On it, all three configurations reach Recall@10 of 0.90 (95% CI 0.70 to 1.00, 10 questions); hybrid has the best MRR (0.85 against 0.80 for keyword and 0.77 for dense), with intervals that overlap. The one question every configuration misses asks how *expensive* training is, where the paper says *cost* and *takes six days*: the vocabulary gap that a semantic embedding model is for.

A second fixture of six papers and five questions measures GraphRAG and routing (E and R); its results are in [GraphRAG](graphrag.md) §11.1.

These numbers show that the harness works. **They say nothing about retrieval quality on real papers.** The curated benchmark (C1 corpus, C3 questions, double annotation) does not exist yet; the exit criterion "measured against a curated benchmark" and the Recall@10 ≥ 90% target of the master plan are open until it does. No fusion, reranking or embedding choice should be read as validated before then.

## 11. Limits of this milestone

| Limit | Consequence | Planned |
|---|---|---|
| No curated benchmark yet | Retrieval and answer quality on real papers are unmeasured | Benchmark work per Benchmark Specification §9 |
| The default embedding is lexical | Questions phrased differently from the paper can be missed in every mode | Configure an embedding service; compare as configuration B on the benchmark |
| The default synthesizer only quotes | Answers are lists of quotations; no reasoning across passages, no comparison in words | Claude synthesizer, measured on the benchmark |
| The Claude synthesizer has not been run against the live API | Tested with a stand-in client only | First run on the dev split, with citation support precision judged |
| No counter-evidence search | An answer does not look for evidence against itself (rule C7); it says so in its coverage | M7 |
| Routing is rule-based | A question that needs a path but lacks the wording a rule looks for gets text search only; its routing record shows what was proposed | Measure misrouting on the curated benchmark; a model or learned router if rules fall short (ADR-024) |
| Reported results depend on extraction | A result that extraction missed or attached to no method cannot be chosen; a row without a method is shown as "Method not named" | Extraction quality work (M3 follow-up), measured on the benchmark |
| Only the first one or two metrics are compared | A question about many metrics at once gets the two it names first, or the most reported one | Revisit with the curated questions |
| No preference between versions of one paper | Every indexed version in the project is searched | With corpus versioning |
| Baseline runs do not survive a restart | A run interrupted by a restart stays `running` | With the workflow runtime (ADR-011) |
| No OCR | Scanned papers have no text to index (M3) | Open |
