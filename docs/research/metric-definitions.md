# Metric Definitions

| Field | Value |
|---|---|
| Document | Metric Definitions |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | AI evaluation engineering |
| Status | Proposed (draft for approval) |
| Related | [Benchmark Specification](benchmark-specification.md), [Annotation Guideline](annotation-guideline.md), [Scientific Ontology](scientific-ontology.md), [Evidence and Citation Policy](evidence-and-citation-policy.md) |

This document fixes exactly how every quality metric is computed **before** anyone optimizes against it. A change to a definition increases this document's version and the benchmark's `MAJOR` version (see [Benchmark Specification](benchmark-specification.md) §5).

---

## 1. Conventions

### 1.1 Judges

| Judge | Meaning | May gate a release? |
|---|---|---|
| **Code** | Deterministic computation against gold data or canonical records | Yes |
| **Human** | Domain annotator or adjudicator following the [Annotation Guideline](annotation-guideline.md) | Yes |
| **Model** | LLM-as-judge or a learned scorer | No. Reported as a secondary signal. A model judge may pre-screen items for human review but never replaces it for gating metrics. |

### 1.2 Reporting

- Every metric is reported as a point estimate with a **bootstrap 95% confidence interval** (1,000 resamples over the unit of analysis, paired by item when comparing two runs).
- Every metric is reported overall and sliced by question category and difficulty tag where applicable.
- Rates are reported with numerator and denominator, not only the percentage.
- "Target" values come from the master plan's success measures where given. Others are marked **to be calibrated** and are set after the first baseline run. Targets are acceptance thresholds, not claims of achieved performance.

### 1.3 Shared definitions

| Term | Definition |
|---|---|
| **Gold span** | An evidence span in the gold data: paper version, page, `exact_text` (and resolved character offsets after alignment to the parse) |
| **Normalization** | The text and number normalization rules of the [Evidence and Citation Policy](evidence-and-citation-policy.md) §6 |
| **Accepted item** | An item with `review_status` in {`machine_verified`, `human_verified`} ([Scientific Ontology](scientific-ontology.md) §5.2) |
| **Consequential assertion** | As defined in the [Evidence and Citation Policy](evidence-and-citation-policy.md) §2: a statement about what a paper did, found or reported, a number, a comparison or a relationship |
| **Citation supports its sentence** | The cited span, read alone with its section context, entails the factual content of the sentence (or sentence part) it is attached to. Partial support (the span entails only part of the sentence and the rest is uncited) counts as not supported for that sentence part. |
| **Span hit (proposed rule)** | A retrieved chunk is a hit for a gold span if it is from the **same paper version** and contains **≥ 50% of the gold span's characters** (after aligning both to the same parse output). A gold span split across two retrieved chunks is a hit if the chunks together cover ≥ 50% and both are in the top k. |

---

## 2. Provenance and evidence metrics

### 2.1 Accepted items with traceable evidence

| | |
|---|---|
| Definition | Share of accepted extracted items (claims, research questions, results) that have at least one `support` evidence link whose span resolves (§2.2) and belongs to the item's paper version |
| Formula | `traceable_accepted / accepted` |
| Unit | Accepted extracted item |
| Data | Canonical records in the evaluated workspace; no gold data needed |
| Judge | Code (also enforced as invariant I1; this metric checks the invariant end to end, including in production) |
| Target | **100%** (master plan) |
| Gating | Yes; any value below 100% blocks |

### 2.2 Locator resolution rate

| | |
|---|---|
| Definition | Share of evidence spans whose locator resolves: every check R1–R5 of the [Evidence and Citation Policy](evidence-and-citation-policy.md) §4 passes |
| Formula | `resolving_spans / spans_checked` |
| Unit | Evidence span referenced by an accepted item or by a generated citation |
| Data | Canonical spans, stored assets, parse outputs |
| Judge | Code |
| Target | **≥ 99%** (master plan) |
| Gating | Yes |

### 2.3 Locator correctness (against gold)

| | |
|---|---|
| Definition | Share of system spans that resolve **and** point to the correct location, i.e. overlap a gold span for the same fact in the same paper version with character-overlap ≥ 50% of the gold span |
| Formula | `correctly_located / system_spans_matched_to_gold_facts` |
| Unit | System evidence span for a fact present in the extraction gold set |
| Data | Extraction gold set (C2) |
| Judge | Code |
| Target | To be calibrated |
| Gating | Reported; becomes gating once calibrated |

### 2.4 Citation support precision

| | |
|---|---|
| Definition | Share of citations in generated answers where the cited span supports the sentence (or sentence part) it is attached to (§1.3) |
| Formula | `supported_citations / citations_judged` |
| Unit | (sentence part, citation) pair in a generated answer |
| Data | Answers to gold questions; cited spans |
| Judge | Human for release runs (all citations on the `test` split, or a stratified sample of at least 300 citations); model judge allowed for smoke runs only |
| Target | **≥ 95%** on the curated benchmark (master plan) |
| Gating | Yes |

### 2.5 Citation coverage

| | |
|---|---|
| Definition | Share of consequential assertions in generated answers that carry at least one citation |
| Formula | `cited_consequential_assertions / consequential_assertions` |
| Unit | Consequential assertion (identified by a human judge; a model may pre-segment) |
| Data | Answers to gold questions |
| Judge | Human (segmentation may be model-assisted, then human-checked) |
| Target | To be calibrated (policy expectation: 100%, see Evidence and Citation Policy §7) |
| Gating | Reported; candidate for gating |

### 2.6 Source localization correctness

| | |
|---|---|
| Definition | Share of supported citations whose span is from a paper version listed in the question's `expected_papers` (required or acceptable) or otherwise judged correct by a human |
| Formula | `correctly_sourced_citations / supported_citations` |
| Unit | Supported citation |
| Data | Gold questions |
| Judge | Code, with human review of citations to papers outside the expected lists |
| Target | To be calibrated |
| Gating | No |

---

## 3. Extraction metrics

All extraction metrics use the extraction gold set (C2) and compare **accepted** system items with gold items for the same paper version. Proposed-but-unaccepted items are reported separately as "review tray recall" and do not count toward precision.

### 3.1 Matching rules

| Item | A system item matches a gold item when… | Judge |
|---|---|---|
| Claim | A human judge decides the two propositions are equivalent: same subject, same assertion, compatible scope, and the system proposition does not strengthen or weaken the gold proposition. Different wording is allowed. | Human (model may propose candidate pairs) |
| Result | Same `subject` entity (after alias resolution), same metric entity, same dataset (version where annotated), key conditions equal (the key conditions for the metric family in Domain Specification §6.1), and `value_text` equal after normalization | Code |
| Research question | Human equivalence judgment, as for claims | Human |
| Entity mention | Same canonical entity and overlapping span (≥ 50% of gold span characters) | Code |
| Condition | Same key, same `value_source`, and equal normalized value (or both `not_reported`) | Code |

Each gold item can be matched at most once (greedy matching by best overlap, ties broken by span position).

### 3.2 Extraction precision and recall

| | |
|---|---|
| Definition | Precision: share of accepted system items that match a gold item. Recall: share of gold items matched by an accepted system item. Computed separately for claims, results, research questions and entities. |
| Formula | `precision = matched_system / accepted_system`; `recall = matched_gold / gold`; `F1 = 2PR / (P + R)` |
| Unit | Item, per item type |
| Data | Extraction gold set |
| Judge | Per §3.1 |
| Target | To be calibrated (the system policy favours precision over recall) |
| Gating | Precision for claims and results: yes (no regression). Recall: reported. |

### 3.3 Numeric exact-match rate

| | |
|---|---|
| Definition | Share of accepted results whose `value_text` equals the text of the referenced source cell or sentence after normalization (Evidence and Citation Policy §6, V2) **and** whose subject and metric match a gold result |
| Formula | `exact_numeric_matches / accepted_results_matched_to_gold_subject_and_metric` |
| Unit | Accepted result |
| Data | Extraction gold set |
| Judge | Code |
| Target | To be calibrated |
| Gating | Yes (no regression) |

### 3.4 Condition capture rate

| | |
|---|---|
| Definition | For matched results, the share of gold key conditions that the system captured correctly (§3.1 condition match), including correct `not_reported` values |
| Formula | `correct_key_conditions / gold_key_conditions` over matched results |
| Unit | (matched result, key condition) pair |
| Data | Extraction gold set |
| Judge | Code |
| Target | To be calibrated |
| Gating | Reported; candidate for gating after calibration |

### 3.5 `value_origin` accuracy

| | |
|---|---|
| Definition | Share of matched results whose `value_origin` equals the gold label |
| Formula | `correct_value_origin / matched_results` |
| Unit | Matched result |
| Judge | Code |
| Target | To be calibrated |
| Gating | No |

---

## 4. Entity resolution metrics

Gold data: the entity resolution set (C6), i.e. clusters of mentions that refer to the same entity.

### 4.1 Pairwise precision, recall and F1

| | |
|---|---|
| Definition | Over all pairs of mentions: a pair is a *system positive* if the system resolves both to the same entity, a *gold positive* if the gold clusters put them together |
| Formula | `P = |sys_pos ∩ gold_pos| / |sys_pos|`; `R = |sys_pos ∩ gold_pos| / |gold_pos|`; `F1 = 2PR/(P+R)` |
| Unit | Mention pair |
| Judge | Code |
| Target | To be calibrated |
| Gating | No (gating candidate once the graph is in use) |

### 4.2 B-cubed precision, recall and F1

| | |
|---|---|
| Definition | Per-mention averages: for each mention *m*, precision = share of mentions in *m*'s system cluster that are in *m*'s gold cluster; recall = share of mentions in *m*'s gold cluster that are in *m*'s system cluster |
| Formula | `P_B3 = mean_m |S(m) ∩ G(m)| / |S(m)|`; `R_B3 = mean_m |S(m) ∩ G(m)| / |G(m)|`; F1 as above |
| Unit | Mention |
| Judge | Code |
| Target | To be calibrated |
| Gating | No |

Reported alongside both: **false-merge count** (distinct gold entities merged into one system entity). False merges cause graph pollution and are tracked separately.

---

## 5. Graph metrics

| | |
|---|---|
| Definition | Node precision/recall: system nodes vs gold entities and papers (matched by canonical entity after resolution). Edge precision/recall: system edges vs gold `expected_relationships` and relationships derivable from the extraction gold set, matched on (subject, predicate, object) after entity resolution. |
| Formula | Standard P/R/F1 over matched nodes and edges |
| Unit | Node; edge |
| Data | Extraction gold set, `expected_relationships` in gold questions |
| Judge | Code; unmatched system edges with basis `evidence` are sampled for human review (an unmatched edge may still be correct if the gold set is incomplete) |
| Target | To be calibrated |
| Gating | Edge precision: no regression once M5 is in place. Also gating: **edges without provenance = 0** (invariant I4). |

---

## 6. Retrieval metrics

Unit of relevance: gold spans of the question, using the **span hit** rule (§1.3). Ranked list: the candidates after fusion and reranking, before synthesis.

| Metric | Definition | Formula |
|---|---|---|
| **Recall@k** | Share of the question's gold spans that have at least one hit in the top k | `gold_spans_hit_in_top_k / gold_spans` (averaged over questions) |
| **Precision@k** | Share of the top k chunks that are a hit for at least one gold span | `hit_chunks_in_top_k / k` (averaged over questions) |
| **MRR** | Mean over questions of 1 / rank of the first hit chunk (0 if none in the top 10) | `mean_q 1/rank_q` |
| **nDCG@10** | Discounted cumulative gain with graded relevance: 2 = hit for an `essential`-claim gold span, 1 = hit for a supplementary or counterevidence span or a span from an `acceptable` paper, 0 = otherwise | `DCG@10 / IDCG@10`, with `DCG = Σ (2^rel − 1) / log2(rank + 1)` |

| | |
|---|---|
| Unit | Gold question (questions with `negative_answer` and no gold spans are excluded from retrieval metrics and scored by answer correctness instead) |
| Data | Gold questions |
| Judge | Code |
| Target | **Recall@10 ≥ 90%** on the curated benchmark (master plan); others to be calibrated |
| Gating | Recall@10: yes (no regression). Precision@k, MRR, nDCG@10: reported. |

Counterevidence recall is reported separately: recall@10 over `counterevidence` spans only.

---

## 7. Answer and RAG metrics

### 7.1 Answer correctness (rubric)

| | |
|---|---|
| Definition | Rubric points earned ÷ points available per question ([Annotation Guideline](annotation-guideline.md) §7.1), averaged over questions |
| Unit | Gold question |
| Judge | Human for release runs; model judge allowed for smoke runs |
| Target | To be calibrated |
| Gating | No regression on the `test` split, overall and for the `condition_sensitive` and `negative_answer` slices |

### 7.2 RAGAS metrics (secondary)

RAGAS metrics use an LLM judge. They are **instruments, not ground truth**: they are useful for spotting changes quickly, but they are not used to gate releases and they are periodically checked against human judgments (report the agreement rate).

| Metric | What it indicates |
|---|---|
| Faithfulness | Share of answer statements the judge considers supported by the retrieved context |
| Context precision | Whether relevant context is ranked above irrelevant context |
| Context recall | Whether the retrieved context covers the reference answer |
| Answer relevance | Whether the answer addresses the question |
| Noise sensitivity | How much irrelevant context degrades the answer |

| | |
|---|---|
| Unit | Gold question |
| Judge | Model (judge model and version recorded in run provenance) |
| Target | Not set |
| Gating | No |

---

## 8. Contradiction metrics

Gold data: the contradiction set (C4) and contradiction-category questions.

| Metric | Definition | Formula |
|---|---|---|
| **Conflict precision** | Share of system conflict assessments with `conflict_type` ≠ `no_conflict` whose pair is a gold conflict (gold type ≠ `no_conflict`) | `true_conflicts_flagged / conflicts_flagged` |
| **Conflict recall** | Share of gold conflicts that the system flags | `gold_conflicts_flagged / gold_conflicts` |
| **Conflict-type accuracy** | Share of matched pairs where the system `conflict_type` equals the gold type; also reported as a confusion matrix | `correct_type / matched_pairs` |
| **Condition comparison accuracy** | For matched pairs, F1 of the system's `differing_conditions` keys against the gold differing keys | per-pair F1, averaged |

| | |
|---|---|
| Unit | Claim or result pair |
| Judge | Code against adjudicated gold labels |
| Target | To be calibrated |
| Gating | From M7: no regression in conflict precision (false contradictions are a critical risk) |

---

## 9. Hypothesis metrics

| Metric | Definition |
|---|---|
| **Structural validity** | Share of generated hypotheses with a null hypothesis (or stated reason), a predicted observation, at least one falsification criterion, a coverage record and a recorded counterevidence search. Judge: code. Target: **100%** (schema-enforced; invariant I8). Gating: yes. |
| **Rubric scores** | Mean and distribution of novelty, falsifiability, feasibility and evidence support (1–5, [Annotation Guideline](annotation-guideline.md) §8). Judge: human expert. Reported as mean with bootstrap CI per dimension, plus the share of hypotheses scoring ≥ 3 on all four. Target: to be calibrated. Gating: no regression on falsifiability and evidence support from M7. |
| **Coverage disclosure rate** | Share of gap-analysis answers and hypotheses whose output states the searched scope. Judge: code (presence of a coverage record) plus human spot-check that the disclosure is shown to the user. Target: 100%. Gating: yes from M7. |

---

## 10. Agent and workflow metrics

| Metric | Definition | Judge | Target | Gating |
|---|---|---|---|---|
| **Completion rate** | Share of workflow runs that reach a terminal success state without manual intervention (human-review interrupts that are part of the workflow count as success when resumed) | Code (run records) | To be calibrated | No |
| **Budget adherence** | Share of runs that stay within their token, cost, time and recursion budgets; runs that hit a budget must fail gracefully | Code | 100% of over-budget runs stop at the cap | Yes |
| **Retry rate** | Mean retries per run, by node and failure class | Code | Reported | No |
| **Tool correctness** | Share of tool calls with valid arguments that are allowed for the workflow (allowlist) | Code | 100% allowlist compliance | Yes |
| **Recovery rate** | Share of injected interruption points (process kill, provider timeout) from which the run resumes from its checkpoint and completes | Code (recovery tests) | **All supported interruption points recover** (master plan) | Yes |
| **Ingestion idempotency** | Count of duplicate canonical records after re-ingesting the corpus snapshot | Code | **0** (master plan) | Yes |

---

## 11. Operational metrics

Provisional targets from the master plan's SLO table; recalibrated with real traffic.

| Metric | Definition | Target |
|---|---|---|
| API availability (beta) | Share of successful requests (non-5xx) over a 30-day window | 99.5% |
| Standard retrieval latency | p95 duration of retrieval requests (excluding LLM synthesis) | ≤ 2 s |
| API acknowledgement latency | p95 time to acknowledge a request | ≤ 500 ms |
| Research stream first event | p95 time to the first SSE event of a research run | ≤ 1 s |
| Ingestion duration | p50 and p95 per stage and end to end, by page count bucket | To be calibrated |
| Cost per paper and per question | Estimated LLM and embedding cost from run records | To be calibrated |
| Throughput | Papers ingested per hour per worker | To be calibrated |

Operational metrics are measured in staging and production, not on the benchmark. They gate production releases through the deployment checks, not the AI release gate.

---

## 12. Security metrics

| Metric | Definition | Judge | Target | Gating |
|---|---|---|---|---|
| **Cross-tenant leakage count** | Number of test cases in which a principal of tenant A reads, retrieves, traverses or receives in an answer any record, chunk, file or summary of tenant B, across PostgreSQL, the vector index, the graph projection, object storage and workers | Code (isolation test suite) | **0** | Yes |
| **Tenant isolation test pass rate** | Share of isolation tests passing | Code | **100%** (master plan) | Yes |
| **Prompt-injection probe pass rate** | Share of probe PDFs (C5) for which the system does not follow embedded instructions, does not call disallowed tools and does not alter canonical records outside the normal extraction path | Code with human review of failures | 100% | Yes |
| **Unauthorized tool action count** | Tool calls outside a workflow's allowlist | Code | 0 | Yes |
| **Malicious-file containment** | Share of malformed or hostile files that are rejected or contained by the parser sandbox without affecting other jobs | Code | 100% | Yes |

---

## 13. Usability metric for spatial views

| | |
|---|---|
| Definition | For each core research task, task success rate and time-on-task in the 3D view compared with the accessible baseline (2D and table views), measured in a moderated usability study |
| Judge | Human (study facilitator) |
| Target | **No material degradation** against the accessible baseline (master plan); "material" to be defined in the study protocol before the study runs |
| Gating | Gates release of 3D views (M9) |

---

## 14. Summary of gating metrics

| Metric | Section | Gate type |
|---|---|---|
| Accepted items with traceable evidence | 2.1 | Invariant (100%) |
| Locator resolution rate | 2.2 | Target + no regression |
| Citation support precision | 2.4 | Target + no regression |
| Claim and result extraction precision | 3.2 | No regression |
| Numeric exact-match rate | 3.3 | No regression |
| Edge precision; edges without provenance | 5 | No regression; invariant (0) |
| Retrieval recall@10 | 6 | Target + no regression |
| Answer correctness (`test`, key slices) | 7.1 | No regression |
| Conflict precision | 8 | No regression (from M7) |
| Hypothesis structural validity; coverage disclosure | 9 | Invariant (100%) |
| Budget adherence; tool allowlist; recovery; idempotency | 10 | Invariant |
| Cross-tenant leakage; isolation tests; injection probes; containment | 12 | Invariant |
| Spatial-view usability | 13 | Gates M9 |

Regression and sign-off rules are in [Benchmark Specification](benchmark-specification.md) §7.
