# Evidence and Citation Policy

| Field | Value |
|---|---|
| Document | Evidence and Citation Policy |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Scientific data architecture, with AI architecture |
| Status | Proposed |
| Related | [Scientific Ontology](scientific-ontology.md), [Metric Definitions](metric-definitions.md), [Architecture Charter](../architecture/architecture-charter.md) |

This policy defines what counts as evidence, when an extracted item may be shown as a fact, and what a citation in a generated answer must satisfy. It is binding on extraction, retrieval, answer generation, the user interface and evaluation. A system change that cannot satisfy this policy is not released.

---

## 1. Purpose and scope

The product's value depends on researchers being able to trust that a statement links to a source that actually says it. This policy covers:

- extracted items: claims, research questions, results, conditions, entity mentions and relationships;
- citations in generated output: answers, reports, comparisons, conflict assessments and hypotheses;
- how verification status is shown to users.

It does not decide whether a paper's claims are *true*. It decides whether we have faithfully recorded what a source says, where it says it, and under what conditions.

---

## 2. Definitions

| Term | Definition |
|---|---|
| **Evidence span** | An immutable, exact location in a specific paper version: text range, table cell(s), figure or caption (Ontology §3.3). |
| **Locator** | The data needed to find a span again: paper version, asset, parse run, pages, offsets or cell references, bounding boxes. |
| **Resolves** | A locator passes every check in §4. |
| **Extracted item** | Anything the system proposes from a document: claim, research question, result, condition, entity mention, relationship. |
| **Accepted** | Review status `machine_verified` or `human_verified` (Ontology §5.2). |
| **Consequential assertion** | A sentence in generated output that states what a source did, found, reported, measured, proposed or concluded; any number; any comparison between works; any statement that a relationship exists. Transitional sentences, restatements of the user's question and explicitly labelled reasoning are not consequential assertions. |
| **Citation** | A link from a sentence in generated output to one or more evidence spans. A link to a whole paper, without a span, is a *reference*, not a citation. |
| **Supports** | A span supports a sentence when the span, read alone with its immediate section context, entails the sentence's factual content, including its scope and conditions. |

---

## 3. What may be cited

**May be cited as evidence:**

- text, table cells, figures and captions from a paper version's primary asset or supplementary assets;
- reference entries (for bibliographic statements only, e.g. "X cites Y");
- a human reviewer's recorded assertion, shown as such (`human_asserted`), never as the paper's content.

**Must never be cited as evidence:**

- LLM-generated text of any kind, including earlier answers, summaries and drafts;
- GraphRAG community summaries or any other derived summary;
- graph edges, similarity scores or positions in a visualization;
- metadata from third-party APIs, for scientific content (metadata is acceptable for bibliographic fields such as title, authors and venue, labelled with its source);
- the system's own extraction of another paper's content, when the original span is available (cite the original span).

Abstracts may be cited, but a result stated only in an abstract should be accompanied by the table or section that reports it when one exists, since abstracts often omit conditions.

---

## 4. Locator resolution

A locator resolves only if all of these checks pass:

| Check | Rule |
|---|---|
| **R1 Asset integrity** | The referenced asset exists, is not deleted, and its stored bytes still hash to the recorded `sha256`. |
| **R2 Version match** | The asset belongs to the span's `paper_version_id`, and the parse run belongs to that asset. |
| **R3 Text match** | For text spans, the parse output at `char_start..char_end` on the stated pages, normalized (§6), equals the span's `normalized_text`. For table spans, every referenced cell exists and its normalized text equals the recorded text. |
| **R4 Geometry** | Every bounding box lies within its page's dimensions and on the stated page. |
| **R5 Visibility** | The pages and coordinates refer to the PDF the user is shown. If evidence was taken from another rendering (e.g. LaTeX source or HTML), it has been mapped to the PDF and the mapping passed R3 against the PDF's own text layer, or the span is marked `not_highlightable` and cannot be used to accept a numeric result. |

The locator resolution rate is measured continuously in production (Metric Definitions), and a failing locator demotes dependent accepted items to `disputed` with reason `locator_failure`.

---

## 5. Verification of extracted items

Verification is layered. Each layer is recorded on the evidence link (`claim_evidence`, `result_evidence`, `relationship_evidence`) with the verifier's identity and version.

| Layer | What it checks | How | Required for |
|---|---|---|---|
| **V1 Quote and locator check** | The quoted text the extractor returned exists in the source at the stated location, and the locator resolves (§4). | Deterministic code. No model. | Every accepted item |
| **V2 Numeric check** | Every number in a result or numeric claim equals a number in the cited table cell or sentence, after numeric normalization (§6.2). Units, percent signs and `±` parts match. | Deterministic code. No model. | Every accepted item that contains a number |
| **V3 Support check** | The cited span supports the extracted proposition, including its scope and conditions (§2 "Supports"). | An independent verification step: a different prompt and role from the extractor, given only the span, its section context and the proposition, with no access to the extractor's reasoning. Where feasible, a different model from the extractor. | Accepting a claim, research question or relationship as `machine_verified` |
| **V4 Human review** | A qualified reviewer confirms or rejects the item. | Review interface | `human_verified`; resolving `disputed` items; any item the review policy routes to a human |

Rules:

1. **An LLM never grades its own output.** The extraction call cannot mark its own result as verified. V1 and V2 are code; V3 is an independent call.
2. **`machine_verified` requires V1, plus V2 where numbers appear, plus V3.** A result that passes V1 and V2 is a faithful copy of a reported number; V3 then checks that the result has been attributed to the right method, metric and conditions.
3. **Failure never silently drops data.** A failed check leaves the item `proposed`, records which layer failed and why, and places it in the review tray.
4. **Human review is required** when: an entity merge is ambiguous; an item would become `disputed` or `rejected`; a result's `value_origin` is `unclear`; V3 disagrees with V1/V2 (e.g. the number is right but attributed to the wrong row); or the review policy samples the item for quality control.
5. **Sampling.** A fixed share of `machine_verified` items is sampled for human audit every evaluation cycle. The audit result is reported as the citation and extraction precision (Metric Definitions), not used to silently fix individual items.

---

## 6. Normalization rules

Normalization is used only for *comparison*. The original `exact_text` is always stored and displayed.

### 6.1 Text

1. Unicode NFKC normalization (folds ligatures such as "ﬁ" into "fi" and full-width characters).
2. Remove soft hyphens; join words hyphenated across a line break when the joined word appears elsewhere in the document or the hyphen is at a line end followed by a lowercase letter.
3. Map typographic quotes to straight quotes, and en/em dashes and the minus sign (U+2212) to `-`.
4. Collapse runs of whitespace, including line breaks, into a single space; trim.
5. Remove inline citation markers only when comparing extractor quotes that omitted them (e.g. `[12]`, `(Smith et al., 2020)`); record that this rule was applied.
6. Case is **not** folded. Model and dataset names are case-sensitive in practice.

### 6.2 Numbers

1. Strip thousands separators (`1,024` → `1024`) only when the document consistently uses `.` as the decimal separator.
2. Normalize the minus sign to `-`.
3. Compare the number **as printed**: `0.90` and `0.9` are equal numerically, but `90.1` and `90.12` are not, and no rounding is ever applied to make values match.
4. Percentages are not converted: `45%` does not match `0.45`.
5. `a ± b` is parsed into a value `a` and an uncertainty `b`; both must match.
6. Scientific notation is parsed (`1.2e-3`, `1.2 × 10^-3`) and compared numerically.
7. Bold, underline, asterisks and daggers used to mark best results or footnotes are removed before comparison, and footnote markers are captured as their own span when they change the meaning of a value (e.g. "† reproduced by us").

---

## 7. Citations in generated answers

| Rule | Requirement |
|---|---|
| **C1** | Every consequential assertion carries at least one citation to an evidence span. A reference to a whole paper is not enough. |
| **C2** | Citations point only to evidence allowed by §3, in paper versions the requesting user is authorized to read. |
| **C3** | Every citation's locator resolves (§4) at the time the answer is produced. |
| **C4** | Every cited span supports its sentence (§2). The answer pipeline runs a citation validation step before returning; sentences whose citations fail are rewritten to what the evidence supports, moved into a clearly labelled "unsupported / model reasoning" part, or removed. |
| **C5** | Numbers in answers are copied from accepted results or verified spans, with their key conditions stated in the sentence or immediately after it (e.g. dataset, split, horizon, metric implementation). Numbers are never recomputed, averaged or converted in an answer unless the calculation is shown and labelled as the system's calculation. |
| **C6** | When the evidence is insufficient, the answer says so, states what was searched (corpus snapshot, retrieval modes) and does not fill the gap from model memory. |
| **C7** | Comparisons between works state whether the compared results are `comparable`, `comparable_with_caveats` or `not_comparable` under the Domain Specification §6 rules. Answers that include a counter-evidence search report what was found, including "none found in the searched scope". |

An answer is returned with an **evidence bundle**: every cited span, its locator, its paper version, the item's review status and the verification layers it passed. The bundle is stored with the research run so the answer can be audited later.

---

## 8. Display rules

1. Accepted items are shown as facts, with a one-click path to the highlighted source.
2. `proposed` items appear only in the review tray, marked "unverified".
3. `disputed` items are shown with a visible dispute marker and the reason.
4. `author_interpreted`, `system_inferred` and `human_asserted` items are visually distinct from `measured` and `author_reported` items.
5. Every number is shown with its key conditions, or with an explicit "conditions not reported" marker.
6. Items from retracted or corrected paper versions carry a retraction or correction marker everywhere they appear, including inside answers and exports.
7. Visual proximity, clustering and layout in 2D or 3D views carry no scientific meaning and are never described as similarity or relationship evidence.
8. Exports (Markdown, LaTeX, CSV, PDF) keep citations as resolvable links or full locators, and keep status markers.

---

## 9. Disputes, corrections, versions and retractions

- **Corrections** never edit an extracted item in place. A reviewer creates a corrected version; the old version is superseded and kept (Ontology I2, I6).
- **Disputes** can be raised by any user with researcher or reviewer role. A dispute records the reason, the evidence, and the user. Resolution requires a reviewer.
- **New paper versions** are processed as new versions. Items from the old version remain, linked to the old version. Answers prefer the latest version and say when a cited number changed between versions.
- **Retractions and expressions of concern** are recorded on the paper and propagate a marker to all dependent items, answers and exports (Ontology I12).
- **Takedown or deletion** of an asset invalidates its spans; dependent accepted items become `disputed` with reason `source_removed` until reviewed.

---

## 10. Confidence and scores

- No score produced by a model, retriever, reranker or verifier is presented as the probability that a statement is true.
- Scores are named for what they measure (`retrieval_score`, `rerank_score`, `verifier_score`) and shown, if at all, with that name.
- An LLM's self-reported confidence is not stored as a quality signal for acceptance.
- Where we report uncertainty about the *system's* performance, we use measured rates from the benchmark (e.g. measured citation support precision), with the benchmark version and date.

---

## 11. Rights and quotation limits

- Full text is stored and processed for the tenant that supplied or imported it, under the rights recorded on the paper (Ontology §3.2 `rights`).
- Evidence displayed to a user is shown in the context of the PDF that user's workspace holds.
- Public or shared outputs (exports shared outside the tenant, published benchmark annotations) include short quotations, numbers, locators and bibliographic references only; they never redistribute PDFs or long passages.
- Licensing metadata is never inferred from availability. "Publicly downloadable" does not mean "redistributable".

---

## 12. Changing this policy

Changes to this policy require:

1. a pull request that updates this document and states the reason;
2. an ADR when the change affects verification layers, acceptance rules or citation rules;
3. a benchmark run showing the effect on citation support, numeric accuracy and locator resolution;
4. approval by the scientific data architecture and AI architecture owners.
