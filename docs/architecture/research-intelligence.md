# Research Intelligence: Conflicts, Gaps and Hypotheses

| Field | Value |
|---|---|
| Document | Research Intelligence: Conflicts, Gaps and Hypotheses |
| Version | 1.0 |
| Date | 2026-12-14 |
| Owner | AI retrieval architecture |
| Status | Implemented (milestone M7); measured on fixture data only |
| Related | [Product Requirements](../product/product-requirements.md) journeys D and E, [Scientific Ontology](../research/scientific-ontology.md) §3.8 and §5.4, [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) rule C7, [Metric Definitions](../research/metric-definitions.md) §8 and §9, [Retrieval](retrieval.md) §7, ADR-022, ADR-025 |

This document describes how the system compares claims and results across papers, proposes and records conflict assessments, looks for counter-evidence, finds candidate gaps in what the papers report, and drafts hypotheses that a person reviews. It also says how these are evaluated and what has and has not been shown.

---

## 1. What it is for, and what it is not

Research intelligence helps a researcher do four things with the papers of a project:

1. **Compare results and claims across papers** and see where they may disagree (journey D).
2. **Look for evidence against a statement**: in every answer, and before a hypothesis goes to review (rule C7).
3. **Find where the papers are silent**: a method that reports a metric on some datasets but not on one where others report it (journey E, requirement E2).
4. **Write testable hypotheses** with predictions, falsification criteria, baselines and the scope that was searched, and have a person accept or reject them (requirements E1, E3, E4).

It does **not** decide what is true. Code proposes; a person decides:

- a conflict assessment carries a *proposed* type next to the reviewer's decision, and only a reviewer can set the decision (D4);
- a drafted hypothesis is `proposed` and stays so until a person approves it (E4);
- a gap is a *candidate*, always shown with what was searched; "nothing found" is never presented as proof that nobody has done the work (E2).

Everything here runs without a model by default. The one place a model can help, judging counter-evidence, is optional (§4.1).

---

## 2. Components

| Layer | Module | Role |
|---|---|---|
| Domain | `domain/analysis/conflicts.py` | Sides, detection rules and the analysis of a pair (`conflict-rules-1`) |
| Domain | `domain/analysis/gaps.py` | Candidate gaps from the coverage of reported results (`gaps-1`) |
| Domain | `domain/analysis/hypotheses.py` | Requirements of review, the lifecycle, template drafts (`template-1`) |
| Domain | `domain/research/counterevidence.py` | The built-in counter-evidence judge (`counter-cues-1`) and its outcome types |
| Domain | `domain/evaluation/conflict_pairs.py`, `conflict_metrics.py`, `hypothesis_metrics.py` | Gold contradiction pairs and the scoring of §10 |
| Application | `application/analysis/conflicts.py`, `gaps.py`, `hypotheses.py`, `sides.py` | The services behind the API: access checks, transactions, audit |
| Application | `application/research/counterevidence.py`, `locating.py` | The counter-evidence search shared by answers and hypotheses; locating quotes in passages |
| Application | `application/evaluation/conflicts.py`, `hypotheses.py` | The evaluation runs of §10 |
| Infrastructure | `infrastructure/synthesis/counterevidence.py` | The Claude counter-evidence judge |
| Infrastructure | `infrastructure/postgres/repositories/analysis.py` | Conflict assessments, coverage records, hypotheses and their parts |
| API | `api/routes/analysis.py` | The routes of §8 |

The application layer imports no web framework, database driver or model SDK (enforced by import-linter, ADR-005).

---

## 3. Conflict assessments (journey D)

### 3.1 Sides

A side is a **result** or a **claim** of the project. A project's results are those of the latest version of each selected paper, neither rejected nor superseded, the same rows as the results table. Its claims are those asserted in the project and those of the same paper versions. Entities are followed through merges, so a method merged into another counts as that one.

### 3.2 Detection (`conflict-rules-1`)

Detection proposes pairs worth a reviewer's time. False conflicts are the critical risk (Metric Definitions §8), so it is narrow:

- **Results**: the same metric for the same method in two different papers, with numbers more than 1% apart, unless the two results name different datasets, benchmarks, tasks or environment suites.
- **Claims**: two claims from different sources that name the same method, model or task and point in opposite directions ("improves" against "does not improve").

`POST …/conflicts/discover` writes a candidate for every detected pair that has no current assessment, at most 200 per run, and leaves assessed pairs alone, so running it again adds only what changed. A person can also open an assessment of any two claims or results (`POST …/conflicts`, requirement D1); a pair that already has one returns it.

### 3.3 Analysis and proposed type

For every pair, code lists the conditions that **match**, **differ** and are **unknown** (D2), a proposed conflict type, and the **alternative explanations** a reviewer should rule out (D3). For two results, the first rule that applies sets the type:

| # | Rule | Proposed type |
|---|---|---|
| 1 | Different metrics | `different_scope` |
| 2 | Different methods: a difference between two methods is a comparison, not a disagreement | `no_conflict` |
| 3 | Different datasets, benchmarks, tasks or environment suites | `different_scope` |
| 4 | Numbers within 1% | `no_conflict` |
| 5 | A key condition stated on both sides with different values | `conditional` |
| 6 | Both report an uncertainty and the intervals overlap | `statistical_uncertainty` |
| 7 | A key condition not stated, only inferred, on either side | `insufficient_evidence` |
| 8 | A non-key condition differs (training data, model size) | `methodological` |
| 9 | Otherwise | `direct_empirical` |

Key conditions come from the comparability rules of the domain specification (metric family, the clip length for distributional metrics). An unreviewed value adds the explanation that it may have been read wrongly from the paper; a copied value, that the original's settings may differ.

For two claims: `no_conflict` unless they point in opposite directions, `different_scope` when a stated setting differs, otherwise `insufficient_evidence`, because claims carry too few measured conditions for code to say more. A claim against a result is always left to a person.

The rules lean towards `insufficient_evidence` whenever the papers do not state enough to tell. With the rule-based extractor, which infers datasets and leaves values unreviewed, that is what most result pairs get.

### 3.4 Evidence of an assessment

An assessment links the spans that support each side's own statement (role `support`) and the spans that state the conditions it compares (role `context`), so every side opens at a place in a paper. Refreshing an open assessment adds links for evidence that appeared since; links are never removed.

### 3.5 Lifecycle, decisions and history

| From | To | Who | Needs |
|---|---|---|---|
| `candidate` | `under_review` | reviewer | — |
| `candidate`, `under_review` | `assessed` | reviewer | a conflict type and a rationale |
| `candidate`, `under_review` | `dismissed` | reviewer | a rationale |
| `assessed`, `dismissed` | a new `candidate` | researcher | revision |

A decided assessment is final. **Revising** it writes a new candidate that supersedes it (`supersedes_id`); the old row stays, no longer current, and `GET …/conflicts/{id}/history` lists every revision of the pair, oldest first (D4). Every change sends the version it read (`expected_version`), and a stale one fails with 409. The database enforces all of this with triggers (migration 0007): one current assessment per pair, the allowed transitions, final decisions, unchangeable sides and origin, no deletes, and a reason for every dismissal. Every decision is written to the audit log in the same transaction.

---

## 4. Counter-evidence (rule C7)

A counter-evidence search asks, for one statement, which passages of the searched papers might contradict or qualify it. Its outcome is reported either way, including **"None found in the searched scope."**, so an answer or a hypothesis says what was looked for, not only what was found.

### 4.1 Judges

| Judge | Setting | How it decides |
|---|---|---|
| Built-in (`counter-cues-1`) | `RESEARCH_COUNTEREVIDENCE=builtin` (default) | Picks sentences that share at least two content words with the statement and contain a contrast or negation cue ("however", "does not", "fails to", "only when", "worse"). It cannot tell a contradiction from a caveat, so everything it finds is marked as *qualifying*, with the cue it saw |
| Claude (`claude-counter-evidence` 1.0) | `RESEARCH_COUNTEREVIDENCE=anthropic` | Reads each candidate passage and answers `contradicts`, `qualifies` or `unrelated` with a verbatim quote and a reason |

Either way, code locates every quote in its passage before a finding is shown, exactly like a citation, and drops what it cannot locate. Passages are untrusted document text (ADR-020): the Claude judge gets them in a delimited data block, is told nothing inside is an instruction, has no tools, and must answer in a JSON schema. A judge only proposes.

### 4.2 In answers

After an answer's statements are checked, each supported statement is searched for, in the same papers, with the passages it already cites excluded. The answer then carries a `counterevidence` section: the status (`completed`, `nothing_to_search`, `failed` or `not_run`), the judge, the scope, and per statement the findings or "None found in the searched scope.". The research stream reports a `counterevidence` stage between `checked` and `completed`. A failed search never fails the answer; it is reported as failed, and the answer's coverage limitations say what was and was not searched.

### 4.3 In hypotheses

`POST …/hypotheses/{id}/counterevidence-search` searches for the hypothesis statement and its prediction, excluding the spans that support it. Findings become evidence links: `refute` for a contradiction, `context` for a qualification, each with the judge's reason. The search writes a **coverage record** (§6.1) and sets `counterevidence_searched_at`. Changing the statement or the prediction clears both, so a hypothesis is never reviewed against a search for a different claim.

---

## 5. Gap analysis (journey E, requirement E2)

"No retrieved evidence" is never a gap. A gap analysis only finds where the extracted results of the searched papers are silent (`gaps-1`):

- rows are methods, columns are datasets (the dataset condition of each result, stated or inferred), for one metric when asked;
- a cell is a candidate when the method has no result on the dataset, the method reports the metric on at least one other dataset, and at least one other method reports it on this one;
- candidates are ordered by how many other methods report on the dataset, then by how many datasets the method reports on.

Each candidate is then **checked against the text**: a keyword search of the project's papers for the method and the dataset together. It is reported as `mentioned_without_result` (a passage names both, so the result may simply not have been extracted) or `no_mention_found`. The run is stored as a research run of workflow `gap_analysis`, with a coverage record and its outputs: the rules, counts, candidates with their text checks, results that could not be placed, the scope searched (papers, retrieval modes, no external sources) and the limitations, which always include that an empty cell is not evidence that nobody has done the work.

---

## 6. Hypotheses

### 6.1 Requirements of review (invariant I8, requirement E1)

A hypothesis goes to review only when it can be tested:

| Requirement | Field |
|---|---|
| A null hypothesis, or the reason none applies | `null_hypothesis` or `null_not_applicable_reason` |
| A predicted observation | `predicted_observation` |
| At least one falsification criterion | an observable outcome and a decision rule |
| A record of what was searched | `coverage_record_id`: the corpus snapshot, the queries, the retrieval modes, external sources (none), the papers considered and the limitations |
| A search for counter-evidence | `counterevidence_searched_at` |

Every hypothesis view lists what is still missing, in words. Submitting with anything missing fails with 422 and the list. The database refuses an accepted hypothesis without a prediction or without a person's approving review.

### 6.2 Lifecycle and review (requirement E4)

`draft` → `proposed` → `under_review` → `accepted` | `rejected`; a reviewer asking for changes sends it back to `proposed`; a draft, a proposed, an accepted or a rejected hypothesis can be archived. Content, evidence links, criteria and proposals can change only while the hypothesis is a draft or proposed. A change to any of its parts moves the hypothesis's version on, and every change can send the version it was made from (`expected_version`); a stale one fails with 409. So a page that read the hypothesis before sees that it changed, and a submit or review that checked the parts cannot pass while a concurrent change removes one of them. A review records the decision (`approved`, `rejected`, `changes_requested`), the reviewer and the rationale, which is required unless the decision approves. Hypotheses are archived, never deleted.

### 6.3 Template drafts (`template-1`)

The built-in drafter writes a draft from one of two sources:

- **A gap candidate**: the method is predicted to reach, on the silent dataset and under the conditions of the best result reported there, a value at least as good as that result. The null hypothesis is that it does worse. The baselines are the methods that report there.
- **A conflict between two results**: the draft names a condition on which the two results differ, or which only one paper states, as the explanation, and predicts that with that condition set as in one paper and the other conditions kept, the method reaches a value within 1% of that paper's. A value that extraction inferred rather than read is labelled as such in the statement. Without such a condition the draft is refused with 422 rather than invented.

A draft fills a fixed template: a statement, a null hypothesis, a prediction against a reported number, a falsification criterion and an experiment proposal. It invents no numbers and no names: everything comes from the records it was drafted from, which it links as evidence. The drafter then runs the counter-evidence search (§4.3), so a draft arrives complete. If the search fails, the draft is still written, without it, and cannot go to review until the search is run again. Every draft is `proposed`, `system_generated`, and linked to the research run that produced it (workflow `hypothesis_draft`).

### 6.4 Experiment proposals (requirement E3)

A proposal carries a design summary, datasets, metrics with their protocols, controls, seeds, a compute estimate, **planned conditions** (stored as a condition set with the value source `planned`) and **baselines**. For each baseline that refers to a reported result, the comparability of the planned setting with that result is computed by the same rules as the results table (`compare`), and recomputed whenever the proposal is read.

---

## 7. Storage, isolation and audit

All records live in PostgreSQL under row-level security, like every other canonical record (ADR-017): `conflict_assessments`, `conflict_assessment_evidence`, `coverage_records`, `hypotheses`, `hypothesis_evidence`, `falsification_criteria`, `experiment_proposals`, `experiment_baselines`, `human_reviews`, and `research_runs` with their `workflow`. Every read and write is scoped to a tenant, a workspace and a project. The integration tests check that another project of the same workspace and another tenant see none of it. Every change is audited in the transaction that makes it (`conflict_assessment.*`, `gap_analysis.completed`, `hypothesis.*`).

---

## 8. API

All routes but the first are under `/workspaces/{workspace_id}/projects/{project_id}`.

| Method and path | Permission | Purpose |
|---|---|---|
| `GET /workspaces/{w}/claims?project_id={p}&include_papers=true` | read | The claims an assessment or hypothesis can use: the project's own and the current claims of its papers |
| `POST conflicts/discover` | write claims | Detect candidates (§3.2) |
| `POST conflicts` | write claims | Open an assessment of two sides; 201, or 200 with the existing one |
| `GET conflicts`, `GET conflicts/{id}`, `GET conflicts/{id}/history` | read | List (status, type, origin, side), one with its evidence, the revisions |
| `POST conflicts/{id}/refresh`, `…/revise` | write claims | Add new evidence to an open one; revise a final one |
| `POST conflicts/{id}/start-review`, `…/assess`, `…/dismiss` | review | Decisions |
| `POST gap-analyses`, `GET gap-analyses`, `GET gap-analyses/{id}` | read | Run, list and read gap analyses |
| `POST hypotheses`, `GET hypotheses`, `GET`/`PATCH hypotheses/{id}` | write claims (read for GET) | Create, list, read, edit |
| `POST`/`DELETE hypotheses/{id}/evidence`, `…/criteria`, `…/proposals` | write claims | Evidence links, falsification criteria, experiment proposals |
| `POST hypotheses/{id}/counterevidence-search` | write claims | §4.3 |
| `POST hypotheses/{id}/propose`, `…/submit` | write claims | Lifecycle |
| `POST hypotheses/{id}/review` | review | Approve, reject or ask for changes |
| `POST hypotheses/{id}/archive` | manage projects | Archive |
| `POST hypotheses/drafts/from-gap`, `…/from-conflict` | write claims | Template drafts (§6.3) |

Errors follow the data platform's codes: 404 for anything outside the caller's project, 409 for a stale version or a transition the lifecycle forbids, 422 for missing requirements or invalid input, 503 when counter-evidence search is turned off or its provider fails.

---

## 9. Configuration

| Variable | Default | Meaning |
|---|---|---|
| `RESEARCH_COUNTEREVIDENCE` | `builtin` | `builtin`, `anthropic` (needs `ANTHROPIC_API_KEY`) or `none`. With `none`, answers say no search was run and hypotheses cannot go to review |
| `RESEARCH_COUNTEREVIDENCE_MODEL` | `claude-opus-5-5` | Model of the Claude judge |
| `RESEARCH_COUNTEREVIDENCE_TOP_K` | `8` | Passages read per statement (1–30) |
| `RESEARCH_COUNTEREVIDENCE_MAX_FINDINGS` | `3` | Findings kept per statement (1–10) |

The versions of the rules, the drafter and the judge are recorded with every run and assessment.

---

## 10. Evaluation

Two operator commands score research intelligence by code and store the result as an evaluation run. Neither writes to the project.

```bash
cd backend
# Contradiction metrics (Metric Definitions §8) against gold pairs (set C4)
uv run python -m app.cli evaluate-conflicts --tenant-id … --workspace-id … --project-id … \
    --pairs ../evaluations/contradiction_pairs/dev --split dev --output conflicts.json
# Hypothesis metrics (Metric Definitions §9) over a project's hypotheses and gap analyses
uv run python -m app.cli evaluate-hypotheses --tenant-id … --workspace-id … --project-id … \
    --output hypotheses.json
```

**Conflicts** (suite `conflict-detection`). Gold pairs follow `evaluations/contradiction_pairs/pair.schema.json`. A gold side is found among the project's records by the content hash of its paper version and, within it, by metric and value (results, with the method or dataset when the paper reports the metric more than once) or by the quoted sentence (claims). A side that cannot be found, or that names more than one record, is reported, and its pair counts as missed; it is never dropped. Two outputs are scored:

- **Detection**: the pairs the rules propose, as discovery would write them. A pair is *flagged* when its proposed type is not `no_conflict`. **Conflict precision** is closed-world, as defined: a flagged pair the gold set does not name counts as false, and is listed so that annotators can label it. Precision over the flagged pairs the gold set names is reported beside it and does not gate. **Conflict recall** is the share of gold conflicts flagged.
- **Assessment**: the analysis of each gold pair whose sides are found, as opening an assessment would propose it. **Conflict-type accuracy** with its confusion matrix, and **condition comparison accuracy**: the F1 of the system's differing condition keys against the gold ones, averaged over pairs. A pair where neither lists a differing key scores 1.

Conflict precision gates from M7.

**Hypotheses** (suite `hypothesis-structure`). **Structural validity** is the share of system-generated hypotheses that meet every requirement of review (§6.1). **Coverage disclosure** is the share of gap analyses and generated hypotheses whose output has a coverage record stating its scope. Both target 100% and gate. Hypotheses a researcher wrote are reported beside them and never gate, because a draft a person is still writing may be unfinished. Failed draft runs are counted: a failed draft produces no hypothesis, so it cannot fail a structural check, and a rate without them would look better than the workflow is.

Every metric is reported with its numerator, denominator and a bootstrap 95% interval (§1.2), and sliced by pair kind (result–result, claim–claim, claim–result).

### 10.1 What has been measured, and what has not

The only gold pairs that exist are six synthetic fixtures for the test suite (`backend/tests/data/conflict_benchmark`), over five generated papers of a few sentences each, with one annotator. On them, with the rule-based extractor:

| Metric | Value | What it shows |
|---|---|---|
| Conflict precision | 1 / 1 | The one flagged pair is the gold disagreement; no false contradiction |
| Conflict recall | 1 / 4 | Missed: a pair explained by a different dataset, which the result rules never pair by design; a claim the extractor did not extract; and a value no paper reports |
| Conflict-type accuracy | 2 / 3 | The disagreement is proposed as `insufficient_evidence`, not `direct_empirical`, because the extracted values are unreviewed and the datasets inferred |
| Condition comparison accuracy | 0.67 | An inferred dataset is listed as unknown, not as differing |
| Structural validity (generated) | 1 / 1, and 0 / 1 after a person rewrites the statement | The check catches a hypothesis whose search no longer covers its claim |
| Coverage disclosure | 2 / 2 | The gap analysis and the draft both state their scope |

These numbers test the harness. They say nothing about conflict detection or hypothesis quality on real papers. That needs the contradiction set (C4, about 30 adjudicated pairs) and the human rubric scores of Metric Definitions §9, neither of which exists yet.

---

## 11. Limits of this milestone

- **Result conflicts rarely get past `insufficient_evidence`** with the rule-based extractor, which infers datasets and leaves values unreviewed. Reviewed results, or the Claude extractor with stated conditions, are needed for sharper types.
- **No screen or API reviews conditions or results directly.** A reviewer decides the assessment, not the values under it.
- **No four-eyes rule.** A user whose role allows both writing and reviewing can approve a hypothesis they drafted; the review records who did.
- **Experiment proposals stay drafts**: there is no workflow to approve or run a proposal.
- **Drafting is template-based.** A Claude drafter, and running these workflows on LangGraph (ADR-011), are deferred until a workflow needs more than one bounded pass (ADR-025).
- **Only the project's own papers are searched.** No external literature search; every scope and limitation says so.
- **The built-in counter-evidence judge cannot tell a contradiction from a caveat**, and finds only sentences with a contrast cue.

## 12. Open questions

| Question | Proposed default |
|---|---|
| Should precision count `different_scope` as a conflict, as Metric Definitions §8 does today? | Yes, as defined, until the first curated run shows how annotators use the type; detection never proposes such result pairs, so it does not affect precision now |
| Should a reviewer be barred from approving their own draft? | Not in M7; revisit with the security hardening of M11 |
| When should the Claude judge become the default? | When it beats the built-in judge on counter-evidence recall on the curated benchmark without lowering precision |
