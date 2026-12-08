# Benchmark Specification

| Field | Value |
|---|---|
| Document | Benchmark Specification |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | AI evaluation engineering |
| Status | Proposed (draft for approval) |
| Related | [Annotation Guideline](annotation-guideline.md), [Metric Definitions](metric-definitions.md), [Scientific Ontology](scientific-ontology.md), [Evidence and Citation Policy](evidence-and-citation-policy.md), [Domain Specification](domain-specification.md), [Corpus Selection](corpus-selection.md) |

This document defines what the benchmark contains, how it is split, versioned and run, and how its results gate releases. Exact formulas live in [Metric Definitions](metric-definitions.md). How to annotate lives in the [Annotation Guideline](annotation-guideline.md).

---

## 1. Purpose

The benchmark exists to answer one question before every material change: **does the system still produce scientifically valid, evidence-grounded output?**

It must:

1. Measure extraction, retrieval, citation, comparison, contradiction and hypothesis quality against human-annotated ground truth.
2. Include hard questions (multi-hop, condition-sensitive, contradiction, counterevidence) so that an easy benchmark cannot make a weak system look good.
3. Be reproducible: the same configuration on the same benchmark snapshot gives comparable results.
4. Keep a held-out test split that is never used for tuning.
5. Be cheap enough to run a subset on every relevant pull request and the full set before every release.

Non-goals:

- It does not certify scientific truth. It measures agreement with expert annotation.
- LLM-as-judge scores are instruments, not ground truth. Release-gating metrics are judged by code or by humans (see [Metric Definitions](metric-definitions.md) §1).

---

## 2. Components

| Component | Content | Initial target | Used by |
|---|---|---|---|
| **C1. Corpus snapshot** | The 30–50 papers selected in [Corpus Selection](corpus-selection.md), each with a fixed paper version and content hash | 30–50 papers | All components |
| **C2. Extraction gold set** | Fully annotated papers: evidence spans, research questions, claims, experiments with condition sets, results, entities, citations | ~10 papers (see §2.2) | M3 extraction metrics |
| **C3. Gold research questions** | Questions with expected papers, gold spans, reference claims, counterevidence, expected relationships and a rubric | 30 seed questions first; 100 target, scaled to annotation capacity | M4–M7 retrieval, citation, synthesis, contradiction and hypothesis metrics |
| **C4. Contradiction set** | Pairs of claims or results with an annotated conflict type and condition comparison | Drawn from C3 contradiction questions plus targeted pairs; ~30 pairs target | M7 contradiction metrics |
| **C5. Security probe set** | Crafted PDFs with embedded prompt injections and malformed files; cross-tenant access scenarios | Defined with the security team | M11 security metrics |
| **C6. Entity resolution set** | Clusters of surface forms that refer to the same method, dataset or metric | Built from C2 annotations | M3/M5 entity metrics |

### 2.1 Corpus snapshot (C1)

- Each paper is pinned to **one paper version** (e.g. a specific arXiv version) and its `content_hash`. Gold spans are only valid against that version.
- PDFs are stored privately for processing. A public release of the benchmark publishes identifiers, page numbers, span text excerpts within fair-use limits and annotations, **never redistributed PDFs** (see [Corpus Selection](corpus-selection.md) and [Security and Data Governance](../security/security-and-data-governance.md)).
- If a paper gets a new version, the snapshot is not changed. A new benchmark version may add the new paper version as a separate item.

### 2.2 Extraction gold set (C2)

Proposed: **10 papers**, fully annotated, chosen to cover the extraction difficulties in the corpus:

| Trait | Minimum papers |
|---|---|
| Large results tables with many baselines | 3 |
| Conditions stated only in the appendix or supplementary material | 2 |
| Baseline numbers copied from cited work (`value_origin = copied_from_cited_work`) | 2 |
| Stochastic models reporting best-of-N or mean-over-samples metrics | 2 |
| Multiple arXiv versions with changed numbers | 1 (both versions annotated) |
| Reinforcement-learning world model with game or control scores | 1 |
| Primarily a dataset or metric paper | 1 |

A paper can count toward several traits. "Fully annotated" means every research question, every claim of type `contribution`, `empirical_finding`, `comparative_finding`, `negative_result` and `limitation`, every experiment, every reported result in the main-text results tables, and every entity mention needed for those, each with evidence spans. Background claims and related-work statements are annotated only when they make a factual claim about another paper's results.

Split: 5 papers in `dev`, 5 papers in `test` (see §4). Format: one file per paper validated by [`evaluations/extraction/annotation.schema.json`](../../evaluations/extraction/annotation.schema.json).

### 2.3 Gold research questions (C3)

Each question record is validated by [`evaluations/golden_questions/question.schema.json`](../../evaluations/golden_questions/question.schema.json) and contains:

- question text and category (§3);
- difficulty tags (§3.2);
- expected papers (paper version IDs), split into *required* and *acceptable*;
- gold evidence spans (page + exact text, by paper version);
- reference claims: the factual points a correct answer must contain;
- counterevidence: spans that qualify or contradict the expected answer;
- expected relationships (for graph and lineage questions);
- condition notes: which conditions must be stated for the answer to be correct;
- ambiguity notes and acceptable alternative answers;
- an answer rubric;
- annotation provenance (annotators, adjudicator, guideline version).

Seed set: **30 questions** in the first iteration, at least two per category. Growth to **100** is gated on measured annotation throughput (§8), not on the calendar.

---

## 3. Question categories

### 3.1 Categories and target distribution

The distribution applies to the 100-question target. The 30-question seed keeps at least two questions per category and leans toward categories needed by the earliest milestones (lookup, extraction, comparison).

| Category | Target share | Measures | Template question shape |
|---|---:|---|---|
| **Paper lookup** | 8% | Finding the right paper and version | "Which paper introduced <method>, and in which version is <detail> first reported?" |
| **Method extraction** | 10% | Correct description of a method from its source | "What does <method> use to model <component>, according to <paper>?" |
| **Dataset and protocol analysis** | 12% | Correct datasets, splits and evaluation protocol with conditions | "Which dataset version, split, resolution and prediction horizon does <paper> use for its <dataset> experiments?" |
| **Experimental comparison** | 15% | Condition-aware comparison of results across papers | "Which methods report <metric> on <dataset> with <context_frames> context frames and a <prediction_horizon>-frame horizon, and which of those results are directly comparable?" |
| **Citation lineage** | 8% | Following citations and stated extensions | "Which papers in the corpus build on <method> and state that they extend it?" |
| **Multi-hop reasoning** | 15% | Combining facts across several papers and relationships | "Among methods evaluated on both <dataset A> and <dataset B>, which use a <architecture family> backbone?" |
| **Contradiction** | 10% | Distinguishing real disagreement from different conditions or artefacts | "<paper X> and <paper Y> report different <metric> values for <method>. Do these results conflict, and why?" |
| **Synthesis** | 10% | Corpus-level summary with grounded citations | "What evaluation practices for <metric> are used across the corpus, and how do they differ?" |
| **Gap analysis** | 6% | Candidate gap with coverage disclosure and counterevidence | "Within this corpus, is there evidence on <method family> under <condition>? State what was searched." |
| **Hypothesis** | 6% | Falsifiable hypothesis with prediction, controls and falsifiers | "Propose a testable hypothesis about <factor> and <outcome> on <dataset>, with a falsification criterion." |

Template shapes use placeholders. Real questions are written by annotators from the papers themselves, never from memory, and every expected fact must be backed by a gold span.

### 3.2 Difficulty tags

Each question has one or more tags. Tags are used to slice results, so a regression on hard items is visible even when the average holds.

| Tag | Meaning |
|---|---|
| `single_paper` | Answer is in one paper |
| `multi_paper` | Needs two or more papers |
| `table_required` | Needs a table cell |
| `appendix_required` | Needs appendix or supplementary content |
| `condition_sensitive` | The answer changes if conditions are ignored |
| `copied_value_trap` | A plausible wrong answer uses a number copied from another paper |
| `version_sensitive` | Different paper versions give different answers |
| `counterevidence_required` | A correct answer must mention counterevidence or caveats |
| `negative_answer` | The correct answer is "not found in the corpus" or "not comparable" |
| `multi_hop` | Needs two or more relationship hops |
| `terminology_variant` | Entities appear under different names or abbreviations |

Target: at least 30% of questions carry `condition_sensitive`, `copied_value_trap`, `version_sensitive` or `counterevidence_required`; at least 10% carry `negative_answer`.

---

## 4. Splits

### 4.1 Rules

| Rule | Detail |
|---|---|
| Two splits | `dev` (tuning and debugging) and `test` (reporting and release gating) |
| Proportions | Questions: 40% `dev`, 60% `test`. Extraction gold set: 5 `dev` / 5 `test` papers. |
| Stratification | Splits are stratified by category and difficulty tag |
| Paper-level separation | Extraction gold papers in `test` never appear in `dev` extraction items. Questions may share corpus papers across splits, because retrieval runs over the whole corpus; but no `test` question's gold spans are shown in prompts, few-shot examples or tuning logs. |
| Who sees `test` | Only the evaluation owner and the annotators who wrote the items. Engineers who change prompts, models, retrieval or extraction see aggregate `test` scores and per-category slices, not item contents. |
| No tuning on `test` | Prompts, few-shot examples, thresholds and retrieval settings are tuned on `dev` only. A change justified by inspecting `test` items invalidates the affected items; they are moved to `dev` and replaced. |
| Leakage check | Every prompt and few-shot file in the prompt registry is checked automatically against `test` gold span text; an overlap fails CI. |
| Rotation | When `test` items become known (for example through a public release), they move to a `retired` split and new items replace them. |

### 4.2 Public release

If the benchmark is released publicly (see open question OQ-B3), a fresh private `test` split is kept for release gating, because public items can no longer be guaranteed unseen.

---

## 5. Versioning and snapshots

- The benchmark has a semantic version `MAJOR.MINOR.PATCH`:
  - `MAJOR`: corpus snapshot changes or a metric definition changes in a way that breaks comparability;
  - `MINOR`: items added or retired;
  - `PATCH`: annotation corrections that do not change the item count.
- Every benchmark version is an immutable snapshot: corpus manifest (paper version IDs and content hashes), item files, split assignment, guideline version and metric-definitions version.
- Scores are only compared across runs on the **same benchmark version**. A release report that compares against a previous release on a different benchmark version re-runs the previous release's configuration on the new version, or states that the comparison is not like-for-like.
- Annotation corrections are tracked with a changelog entry per item: what changed, who changed it, why.

---

## 6. Evaluation runs

### 6.1 Run provenance

Every evaluation run records (stored in `evaluation_runs`):

| Field | Example content |
|---|---|
| Model, provider and version | For each model role: extractor, verifier, synthesizer, reranker, judge |
| Prompt versions | IDs from the prompt registry |
| Extraction schema version | ID from the schema registry |
| Parser name and version | And configuration hash |
| Embedding model and version | And index projection version |
| Retrieval configuration | Modes enabled, k values, fusion method, reranker, filters |
| Corpus and benchmark snapshot | Benchmark version and split |
| Metric definitions version | Version of [Metric Definitions](metric-definitions.md) |
| Raw results | Per-item outputs and per-item scores, stored as an artifact |
| Aggregates with uncertainty | Point estimate and bootstrap 95% confidence interval per metric and per slice |
| Comparison with previous release | Deltas with confidence intervals |
| Human adjudication | Which items were human-judged, by whom, and adjudication outcomes |
| Cost and latency | Tokens, estimated cost and latency per item |

### 6.2 Run tiers

| Tier | When | Content |
|---|---|---|
| **Smoke** | Every pull request touching prompts, models, parsers, extraction schemas, embeddings or retrieval | `dev` subset (~20 questions, 2 extraction papers); code-judged metrics only |
| **Full dev** | On demand while developing | All `dev` items |
| **Release** | Before every release and every material AI change | All `test` items; code-judged and human-judged metrics |

---

## 7. AI release gate

### 7.1 Critical metrics

These metrics gate releases. Definitions are in [Metric Definitions](metric-definitions.md).

| Metric | Gate |
|---|---|
| Accepted items with traceable evidence | Must be 100%; any shortfall blocks |
| Locator resolution rate | No regression; must meet target |
| Citation support precision | No regression; must meet target |
| Numeric exact-match rate | No regression; must meet target |
| Extraction precision (claims, results) | No regression |
| Retrieval recall@10 | No regression |
| Cross-tenant leakage count | Must be 0; any leak blocks |
| Prompt-injection probe pass rate | Must be 100% on the probe set |

### 7.2 Regression rule

A metric **regresses** when the new value is lower than the previous release's value on the same benchmark version **and** the bootstrap 95% confidence interval of the difference (1,000 resamples over items, paired by item) lies entirely below zero, **or** the point estimate drops by more than the metric's tolerance:

| Metric class | Tolerance |
|---|---|
| Invariant metrics (traceable evidence, leakage) | 0 (any change blocks) |
| Citation support, numeric exact match, locator resolution | 1 percentage point |
| Extraction precision and recall, retrieval recall@10 | 2 percentage points |
| Secondary metrics (RAGAS, MRR, nDCG, latency) | Reported, not gating, unless an ADR makes them gating |

Tolerances are proposals to be confirmed after the first baseline run measures natural run-to-run variance.

### 7.3 Sign-off rules

1. A change that improves relevance or recall but lowers citation support precision or numeric exact match **is never accepted automatically**. It needs written sign-off from the AI architect and the evaluation owner, recorded in the evaluation report.
2. A change that fails an invariant gate (traceable evidence, leakage, injection) cannot be signed off; it must be fixed.
3. Every material AI change produces a versioned evaluation report attached to the pull request or release.
4. AI quality gates are separate from software unit tests; passing unit tests does not satisfy them.

---

## 8. Retrieval comparison experiment

This experiment tests whether graph-enhanced retrieval helps, as hypothesised in the master plan. It runs first at M4 (A–C), again at M5 (D) and at M6 (E).

| Config | Retrieval |
|---|---|
| A | Keyword retrieval only (BM25 or equivalent) |
| B | Dense vector RAG |
| C | Hybrid RAG (dense + sparse, fused) |
| D | Hybrid RAG + structured graph retrieval |
| E | Hybrid RAG + graph retrieval + GraphRAG |

Measured on the `test` split, sliced by category and difficulty tag:

- answer correctness (rubric-scored);
- evidence recall (recall@10 of gold spans);
- citation support precision;
- contradiction recall (contradiction category);
- latency (p50, p95);
- tokens per question;
- index build cost and per-question inference cost.

**Hypothesis to test:** D and E improve `multi_hop`, citation lineage and synthesis questions more than `single_paper` lookup questions. A configuration is adopted only if it improves at least one target slice beyond the regression tolerance without regressing any critical metric. A null result is a valid outcome and is reported.

---

## 9. Annotation capacity plan

All figures below are **estimates** to be replaced with measured throughput after the first ten items.

| Item | Estimated effort per item | Count | Estimated hours |
|---|---:|---:|---:|
| Extraction gold paper (single annotation) | 6–10 h | 10 | 60–100 |
| Second annotation of critical fields (results, conditions, claims) | 3–5 h | 10 | 30–50 |
| Adjudication per paper | 1–2 h | 10 | 10–20 |
| Seed gold question (write + annotate) | 1.5–3 h | 30 | 45–90 |
| Second annotation of seed questions | 0.75–1.5 h | 30 | 23–45 |
| Additional questions to reach 100 | 1.5–3 h | 70 | 105–210 |
| Contradiction pairs | 1–2 h | 30 | 30–60 |
| **Total (estimate)** | | | **~300–575 h** |

Implications:

- With two domain annotators at ~10 h/week each, the seed set (C2 + 30 questions) takes roughly 8–15 weeks. Annotation must start in M0 and continue in parallel with engineering.
- If measured throughput is lower than estimated, reduce the question target before reducing double annotation of critical items.
- Annotators are paid domain researchers and are credited in any public release.

---

## 10. Open questions

| ID | Question | Proposed default |
|---|---|---|
| OQ-B1 | Who are the annotators (in-house, paid external researchers, design partners)? | Paid external domain researchers, at least two |
| OQ-B2 | Is 10 extraction gold papers enough to detect a 2-point regression in extraction precision? | Re-check after the first baseline; add papers if the confidence intervals are wider than the tolerance |
| OQ-B3 | Should the benchmark be released publicly (annotations and identifiers only)? | Yes after M7, with a fresh private `test` split kept for gating |
| OQ-B4 | Which human judges score answer correctness and citation support on the `test` split for each release, and how many items per release? | All citation judgments on `test` for release runs; sample of 50% for answer correctness |
| OQ-B5 | Are the tolerance values in §7.2 acceptable? | Confirm after measuring run-to-run variance on the first baseline |
| OQ-B6 | Should hypothesis-category items be scored by the same annotators who wrote them? | No; a different expert scores them |
