# Annotation Guideline

| Field | Value |
|---|---|
| Document | Annotation Guideline |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | AI evaluation engineering, with scientific data architecture |
| Status | Proposed (draft for approval) |
| Related | [Benchmark Specification](benchmark-specification.md), [Metric Definitions](metric-definitions.md), [Scientific Ontology](scientific-ontology.md), [Evidence and Citation Policy](evidence-and-citation-policy.md), [Domain Specification](domain-specification.md) |

This guideline tells annotators how to produce the gold data described in the [Benchmark Specification](benchmark-specification.md): the extraction gold set and the gold research questions. The vocabulary (claim types, epistemic status, condition keys, `value_origin`) is defined in the [Scientific Ontology](scientific-ontology.md) and the [Domain Specification](domain-specification.md). This guideline explains how to apply it.

---

## 1. Annotators

### 1.1 Qualifications

| Role | Requirements |
|---|---|
| **Annotator** | Graduate-level researcher (PhD student or above, or research engineer with equivalent experience) in video prediction, generative video or world models. Has read at least five papers in the corpus area. Completes the calibration exercise (§2.2). |
| **Adjudicator** | Senior researcher (postdoc or above) in the domain, or the evaluation owner together with a domain annotator. Does not adjudicate items they annotated. |
| **Hypothesis scorer** | Domain expert who did not write the hypothesis item being scored. |

### 1.2 Conduct

- Annotate **only from the pinned paper version** in the corpus snapshot. Do not rely on memory, blog posts, other versions or code repositories.
- Do not use AI assistants to produce annotations. Tools may be used to locate text (search within the PDF), not to decide labels.
- Record uncertainty instead of guessing: use the `ambiguity_notes` field and the `not_reported` condition value.
- Annotators of `test` items do not discuss item contents with engineers who tune the system.

---

## 2. Workflow

### 2.1 Steps

```text
1. Assignment       evaluation owner assigns item + pinned paper version(s)
2. Annotation A     annotator A annotates independently
3. Annotation B     annotator B annotates the critical fields independently (§2.3)
4. Agreement check  automated comparison; disagreements listed
5. Adjudication     adjudicator resolves each disagreement and records the reason
6. Validation       record validated against the JSON Schema; spans resolved against the parse
7. Freeze           item enters the benchmark version with its split label
```

### 2.2 Calibration

Before annotating, every new annotator annotates the same two calibration papers and five calibration questions. Their output is compared with the adjudicated reference. Annotators start real work once their agreement reaches the thresholds in §2.4, or after a review session with the adjudicator.

### 2.3 Double annotation

Critical fields are annotated independently by two annotators:

| Item type | Critical fields (double annotated) | Single annotation allowed |
|---|---|---|
| Extraction gold paper | Results (`value_text`, subject, metric, `value_origin`), condition sets of experiments with results, claims of type `empirical_finding`, `comparative_finding`, `negative_result` | Entities, aliases, citations, research questions, `background` claims |
| Gold question | Expected papers, gold spans, reference claims, counterevidence, condition notes | Difficulty tags, rubric wording (reviewed by adjudicator) |
| Contradiction pair | Conflict type, matching/differing/unknown conditions | Alternative explanations (reviewed by adjudicator) |

### 2.4 Agreement measurement

| Annotation | Agreement measure | Target before adjudication |
|---|---|---|
| Categorical labels (`claim_type`, `epistemic_status`, `value_origin`, `conflict_type`, `value_source`) | Cohen's kappa | ≥ 0.70 |
| Evidence spans | Span-overlap F1: character overlap between the two annotators' spans in the same paper version, computed per item and averaged | ≥ 0.80 |
| Result values | Exact match of `value_text` after normalization ([Evidence and Citation Policy](evidence-and-citation-policy.md) §6) | ≥ 0.98 |
| Expected papers | Set F1 between annotators' required paper lists | ≥ 0.85 |

Agreement below target triggers a guideline review, not just adjudication: low agreement usually means the guideline is unclear. Agreement figures are reported with each benchmark version.

### 2.5 Adjudication

- The adjudicator sees both annotations side by side, not who made them.
- Every decision records: the chosen value, the rejected value, and a one-sentence reason.
- If the paper itself is ambiguous, the adjudicator records the item as ambiguous (`ambiguity_notes`) and lists acceptable alternatives, rather than forcing one answer.

---

## 3. Annotating evidence spans

An evidence span is the exact location that supports an annotation (see [Scientific Ontology](scientific-ontology.md) §3.3).

Rules:

1. **Minimal sufficient span.** Select the shortest contiguous text that, read with its section heading, fully supports the annotation. Usually one sentence; sometimes a clause; rarely more than three sentences.
2. **One fact may need several spans.** If the supporting information is split (e.g. the horizon in the text and the value in a table), annotate each span separately.
3. **Record:** paper version ID, page number (1-based, as in the PDF viewer), `span_kind`, and `exact_text` copied exactly as it appears, including symbols. For table cells, also record the table label (e.g. "Table 3") and the row and column header text.
4. **Bounding boxes are optional** for annotators. The tooling fills them in when the span is resolved against the parse.
5. **Do not paraphrase in `exact_text`.** Paraphrases go in the claim or result fields.
6. **Captions are not results.** A figure caption can support a claim about what the figure shows, but numeric values must come from text or table cells, not from reading a plot.
7. **Footnotes and appendix text are valid spans.** Mark the section kind as `appendix` when relevant.

---

## 4. Annotating claims

### 4.1 What is a claim

A claim is a proposition the paper asserts, reports or concludes. Annotate claims of these types (from the ontology):

| `claim_type` | Annotate when the paper… | Example shape |
|---|---|---|
| `contribution` | states what it proposes or provides | "<paper> proposes <method>, which <does X>." |
| `empirical_finding` | reports an observation from its experiments | "<method> produces <outcome> on <dataset> under <setting>." |
| `comparative_finding` | compares methods under stated conditions | "<method> achieves lower <metric> than <baseline> on <dataset> at <horizon>." |
| `method_property` | states a property of a method (complexity, inputs, architecture) | "<method> conditions on <input> at every step." |
| `negative_result` | reports that something did not work or did not help | "Adding <component> did not improve <metric> on <dataset>." |
| `limitation` | states a limitation of its own work | "<method> degrades for horizons beyond <n> frames." |
| `assumption` | states an assumption required by the method or analysis | "The analysis assumes <condition>." |
| `background` | states a fact about prior work (annotate only if it claims another paper's results) | "<prior method> requires <resource>." |
| `future_work` | states an intended or suggested future direction | "Extending <method> to <setting> is left for future work." |

### 4.2 Writing the proposition

- **Self-contained:** readable without the paper. Replace "our method" with the method name, "this dataset" with the dataset name.
- **Scoped:** include the conditions that the paper attaches to the claim. If the claim only holds at one resolution, say so, and also record the conditions in the condition set.
- **Faithful:** keep the paper's hedges ("on average", "in most settings") in the `qualifiers` field. Do not strengthen or weaken the claim.
- **Atomic:** one proposition per claim. Split "A outperforms B and C on X and Y" into separate claims when the evidence differs.

### 4.3 Epistemic status

Apply the [Scientific Ontology](scientific-ontology.md) §5.1 definitions:

| Status | Decision rule for annotators |
|---|---|
| `measured` | The claim is a quantitative observation from the paper's experiments, supported by a number in a table or sentence. |
| `author_reported` | A factual, non-numeric statement about what the authors did or observed ("we train on…", "we use 4 context frames"). |
| `author_interpreted` | An explanation, generalization or causal interpretation ("this shows…", "this suggests…", "because…"). If in doubt between reported and interpreted, choose `author_interpreted`. |
| `system_inferred`, `human_asserted` | Not used in gold annotation of papers. |

---

## 5. Annotating experiments, conditions and results

### 5.1 Experiments

Annotate one experiment per distinct evaluation setting, typically one per results table or table block with shared conditions. Record the label used in the paper (e.g. "Table 2, <dataset> block"), the task, and the evidence describing the setup.

### 5.2 Condition sets

For every experiment with results, fill the condition keys from the [Domain Specification](domain-specification.md) §5 vocabulary. For each key:

| `value_source` | Use when |
|---|---|
| `stated` | The paper states the value; annotate the evidence span. |
| `stated_elsewhere` | The value is stated in another section of the same paper (e.g. appendix) or explicitly delegated to a cited paper ("following the protocol of <paper>"). Annotate the span that states or delegates it. |
| `inferred` | The value can be reasonably derived (e.g. horizon from "predict frames 3–30"). Record the basis in a note. Use sparingly. |
| `not_reported` | You searched the whole paper version, including appendices, and the value is not given. **Always use this explicitly**; never leave the key blank once you have searched for it. |

Leaving a key absent means "not yet annotated". The minimum keys for any result-bearing experiment are: `dataset`, `split`, `metric_implementation` (or `not_reported`), and the key conditions for the result's metric family listed in the Domain Specification §6.1.

### 5.3 Results

For each reported value in the main-text results tables (and appendix tables when the item calls for them):

| Field | Rule |
|---|---|
| `subject` | The method or model variant the value belongs to, as named in the table row |
| `metric` | The metric as named in the column header; map to the canonical metric entity |
| `value_text` | Exactly as printed: keep decimals, `±`, `%`, bold markers removed; do not round or convert |
| `direction` | From the paper's arrows (↑/↓) or text; otherwise from the metric's convention |
| `value_origin` | See §5.4 |
| `uncertainty` | If the paper reports `±`, CIs, ranges or number of seeds, annotate them with kind and evidence; otherwise `not_reported` |
| `condition_overrides` | Any row-specific condition that differs from the experiment (e.g. a different number of samples for one row) |
| evidence | The table cell span (required) |

### 5.4 `value_origin`: copied baselines

Many papers copy baseline numbers from earlier papers instead of re-running them. This matters for comparability.

| Value | Use when |
|---|---|
| `own_measurement` | The authors ran this configuration themselves (the default for the paper's own method). |
| `copied_from_cited_work` | The table, caption, footnote or text says the number is taken from another paper (e.g. a citation in the cell, "results from <paper>", a dagger with that meaning). Record the cited paper. |
| `reproduced_by_authors` | The authors state they re-ran the baseline themselves. |
| `unclear` | Baseline numbers with no statement of origin. Use this rather than guessing. |

---

## 6. Annotating entities, aliases and citations

### 6.1 Entities

- Annotate methods, models, datasets, metrics, tasks and benchmarks needed for the annotated claims and results. Annotate researchers and institutions only from the title page.
- Use the canonical name from the entity list if one exists; otherwise propose one and mark it `new`.
- Distinguish a **method** (the approach) from a **model** (a specific trained variant, e.g. a size or configuration).
- Distinguish a **dataset** from a **dataset version** (resolution, preprocessing or split variant) when the paper makes the difference.

### 6.2 Aliases

Record every surface form used in the paper for an entity (abbreviations, spelling variants, former names), each with a span. Aliases that are ambiguous across entities (the same abbreviation used for two things) are flagged `ambiguous` and both candidates are noted.

### 6.3 Citations

For the extraction gold set, annotate the reference list entries needed by annotated claims, results with `copied_from_cited_work`, and `stated_elsewhere` conditions that delegate to a cited paper. Record the reference entry span, the parsed reference (authors, title, year), and the in-text citation spans that use it. Full reference-list annotation is not required.

---

## 7. Annotating gold research questions

Each question record must validate against [`question.schema.json`](../../evaluations/golden_questions/question.schema.json).

| Field | How to fill it |
|---|---|
| `question` | Written by the annotator from the papers, in natural researcher phrasing. Do not copy sentences from the papers into the question. |
| `category`, `difficulty_tags` | From [Benchmark Specification](benchmark-specification.md) §3 |
| `expected_papers.required` | Paper versions a correct answer must use |
| `expected_papers.acceptable` | Papers that are valid but not required |
| `gold_spans` | Spans that establish every reference claim, by paper version, page and exact text |
| `reference_claims` | The atomic factual points a correct answer must contain, each linked to gold spans. Mark each as `essential` or `supplementary`. |
| `counterevidence` | Spans that qualify, limit or contradict the expected answer. Required when tagged `counterevidence_required`; otherwise record any you found. |
| `condition_notes` | Conditions the answer must state to be correct (e.g. "must note different FVD sample counts") |
| `expected_relationships` | For lineage and multi-hop questions: the subject–predicate–object triples (ontology §4 vocabulary) the answer relies on |
| `negative_answer` | If the correct answer is "not found in the corpus" or "not comparable", state that and why |
| `ambiguity_notes`, `acceptable_alternatives` | Where reasonable experts could answer differently |
| `rubric` | Scoring criteria for answer correctness (see §7.1) |

### 7.1 Answer rubric

Each question's rubric lists criteria scored 0/1 (or 0/1/2 where partial credit is meaningful):

- each `essential` reference claim present and correct;
- conditions stated where `condition_notes` requires;
- counterevidence or caveats mentioned where required;
- no unsupported consequential assertion (cross-check with citation support);
- correct "not found" / "not comparable" answer for `negative_answer` items.

Answer correctness = points earned ÷ points available (see [Metric Definitions](metric-definitions.md)).

### 7.2 Contradiction pairs

For each pair: the two sides (claims or results with spans), `conflict_type` from the ontology §3.8 vocabulary, and the condition comparison: keys whose values match, keys whose values differ (with both values), and keys unknown on at least one side. Record plausible alternative explanations with evidence where available.

---

## 8. Hypothesis rubric

Hypothesis outputs are scored by a domain expert who did not write the item. Each dimension is scored 1–5.

| Dimension | 1 | 3 | 5 |
|---|---|---|---|
| **Novelty** | Restates a result already reported in the corpus | Plausible extension of existing work; similar ideas appear in the corpus but untested in this form | Not tested in the corpus (per the coverage record) and not an obvious restatement; the expert considers it a meaningful question |
| **Falsifiability** | No observable outcome could contradict it | Has a prediction, but the falsification criterion is vague or lacks a threshold | Clear prediction, measurable outcome, explicit decision rule that would refute it |
| **Feasibility** | Requires unavailable data, compute or tools | Feasible with significant but realistic resources | Feasible with standard datasets and moderate compute; controls and baselines are available |
| **Evidence support** | Motivation is unsupported or misrepresents sources | Motivation cites relevant evidence but misses important counterevidence | Motivation is accurately grounded; counterevidence is found and addressed; coverage limits are disclosed |

Scorers also record two binary checks: `has_null_or_reason` and `has_falsification_criterion`. Both must be true for a hypothesis to count as structurally valid.

---

## 9. Domain-specific edge cases

| Situation | How to annotate |
|---|---|
| **Best-of-N reporting for stochastic models.** Some papers report the best score over N samples per input; others report the mean over samples. | Record `samples_per_input` and `sample_selection` (e.g. `best_of_n`, `mean_over_samples`) as conditions with their values and evidence. If the aggregation is not stated, record `not_reported`. Never assume mean aggregation. |
| **FVD sample count and implementation.** FVD values depend on the number of samples, feature extractor, clip length and resolution. | Record `fvd_sample_count`, `fvd_feature_extractor` and `metric_implementation` for every FVD result. Use `not_reported` explicitly when missing. Do not treat two FVD values as comparable in reference claims unless these match. |
| **Numbers copied from other papers.** | Use `value_origin = copied_from_cited_work` with the cited paper. In questions, add the `copied_value_trap` tag when an answer could wrongly attribute the number. |
| **Conditions only in the appendix or supplementary material.** | Use `stated_elsewhere` with the appendix span. If the supplement is a separate file not in the snapshot, record `not_reported` and add an ambiguity note. |
| **Multiple arXiv versions with changed numbers.** | Annotate only the pinned version. If you know another version differs, add an ambiguity note but do not use its content. Version-sensitive questions pin both versions explicitly. |
| **Bold or underlined "best" markers.** | Do not include formatting in `value_text`. Do not infer comparative claims from bold alone; annotate them only if the text states the comparison. |
| **Values reported only in plots.** | Do not annotate a numeric result. A claim about the trend may be annotated from the text describing the figure. |
| **Reinforcement-learning world model scores.** | Record aggregation (mean, median, IQM), normalization (human-normalized or raw), number of seeds and environment step budget as conditions. |
| **Ranges such as "frames 3–30".** | Record the stated text and, if unambiguous, an `inferred` horizon value with the basis. |

---

## 10. Guideline versioning

- This guideline has a version number. Every annotation records the guideline version it was made under.
- Changes that alter labels (new claim type, changed rule) increase the minor version and trigger a review of affected items in the next benchmark version.
- Clarifications that do not change labels increase the patch version.
- A changelog at the end of this document records each change.

### Changelog

| Version | Date | Change |
|---|---|---|
| 0.1 | 2026-12-08 | Initial draft |
