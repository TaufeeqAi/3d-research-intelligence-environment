# ADR-025: Rules propose and people decide in research intelligence

| Field | Value |
|---|---|
| ID | ADR-025 |
| Title | Rules propose and people decide in research intelligence |
| Status | Proposed |
| Date | 2026-12-14 |
| Deciders | AI retrieval architecture (pending approval) |
| Milestone | M7 Advanced research intelligence |

## Context

M7 adds cross-paper comparison, contradiction candidates, counter-evidence, gap analysis and hypothesis drafting (journeys D and E). Each of these makes a claim about the literature that a researcher may act on: that two papers disagree, that nobody has tested a method on a dataset, that a hypothesis is worth an experiment. False contradictions are a critical risk (Metric Definitions §8), "nothing found" must never read as proof (requirement E2), and AI drafts must wait for a person (requirement E4). There is no curated contradiction set or hypothesis rubric data yet to show that a model does any of this well.

## Problem

Who decides that two results conflict, that a gap exists or that a hypothesis is acceptable, and what produces the proposals they decide on?

## Decision

- **Code proposes, a person decides.** A conflict assessment keeps the *proposed* type, computed by rules, next to the reviewer's decision; only a reviewer sets the decision, and a decision is final. A revision is a new assessment that supersedes the old one, so the history is kept. A gap is a *candidate*, shown with the scope searched. A drafted hypothesis is `proposed` until a person approves it. The database enforces the lifecycles with triggers, so no code path can skip them.
- **Detection and analysis are rules** (`conflict-rules-1`), not a model. They are narrow by design: results pair only for the same metric, the same method, different papers, no differing setting and numbers more than 1% apart. Claims pair only when they name the same subject and point in opposite directions. The proposed type follows an ordered rule table and leans towards `insufficient_evidence` whenever the papers do not state enough to tell.
- **Gaps come from the coverage of reported results** (`gaps-1`), never from retrieval returning nothing, and every candidate is checked against the text of the papers.
- **Drafts are templates** (`template-1`) filled from the records they are drafted from. A draft invents no number and no name, links what it used as evidence, and is refused when the records give nothing to predict against.
- **Counter-evidence is searched for every answer and every hypothesis**, and reported either way, including "none found in the searched scope". The judge is pluggable: a built-in cue judge (`counter-cues-1`, the default, no model) or Claude. Either way code locates every quote in its passage before a finding is shown, as for citations.
- **A hypothesis goes to review only when it is testable** (invariant I8): a null hypothesis or the reason none applies, a prediction, a falsification criterion, a coverage record and a counter-evidence search. Changing the claim clears the search.
- **The workflows run as bounded in-process steps** inside the API request, like baseline answering (ADR-022), not on LangGraph (ADR-011): each is one pass with no tool loop, no branch a model chooses and no wait for a person inside the run. The waits for a person are lifecycle states of stored records instead.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| A model classifies conflict types | No gold data to show it beats rules, and a confident wrong "contradiction" is the costliest error. Becomes worth it when the contradiction set shows rules leave most pairs at `insufficient_evidence` and a model judge does better on the same pairs |
| A model drafts hypotheses | Produces fluent text that can carry invented numbers; the template cannot. Worth adding behind the same lifecycle once the rubric scores of Metric Definitions §9 can measure it |
| Let the system accept its own assessments or hypotheses above a confidence threshold | Contradicts requirement E4 and D4; confidence is not calibrated |
| Report counter-evidence only when found | Hides whether anyone looked; rule C7 requires the outcome either way |
| Run the workflows on LangGraph now | Adds a checkpointer and a graph runtime for single-pass work. Reconsidered when a workflow needs several retrieval rounds, tools or a human interrupt inside a run |

## Consequences

**Positive**

- No contradiction, gap or hypothesis reaches a researcher as settled without a person's decision, and the reason for every proposal is recorded.
- Everything is deterministic and runs without a model or network access by default, so it is testable rule by rule and works in a restricted deployment.
- The evaluation scores exactly what a user sees: detection as discovery writes it, the analysis as an opened assessment proposes it.

**Negative / costs**

- With the rule-based extractor, most result conflicts get `insufficient_evidence`; sharper types need reviewed results and stated conditions.
- Rules miss paraphrased claims and pairs that differ in a setting, so recall is low by design.
- Template drafts are plain and narrow: two kinds, from gaps and from result conflicts.
- The built-in counter-evidence judge cannot tell a contradiction from a caveat.

## Security implications

The rules and templates read only canonical records of the caller's project. Passages given to the Claude judge are untrusted (ADR-020): delimited, never instructions, no tools, a schema-bound reply, and every quote located by code. All records are tenant-, workspace- and project-scoped under row-level security (ADR-017), and every decision is audited in the transaction that makes it.

## Operational implications

The versions of the rules, drafter and judge are recorded with every assessment, run and coverage record. Two operator commands, `evaluate-conflicts` and `evaluate-hypotheses`, store evaluation runs; conflict precision, structural validity and coverage disclosure gate releases from M7.

## Migration implications

Each rule set, the drafter and the judge sit behind one function or port. A model classifier or drafter can be added as another proposer without changing the lifecycles, the API or the stored records; its version is recorded beside the rules'.

## Validation criteria

- [x] A conflict decision is final, revisions keep the history, and only a reviewer decides (database triggers; `test_a_reviewer_decides_and_a_revision_keeps_the_decision_in_the_history`).
- [x] A hypothesis cannot be accepted without the requirements of review or a person's approval (`test_a_hypothesis_goes_to_review_only_when_it_can_be_falsified_and_a_person_accepts_it`).
- [x] Answers and hypotheses report counter-evidence or "none found in the searched scope" (`test_an_answer_reports_counterevidence_or_none_found_in_the_searched_scope`).
- [x] The evaluation commands score precision, recall, type accuracy, structural validity and coverage disclosure, and store the run.
- [ ] On the contradiction set (C4), conflict precision is at least the threshold agreed before the first curated run.
- [ ] Structural validity and coverage disclosure are 100% on the hypotheses of the curated benchmark projects.

## Reconsider when

The contradiction set shows that a model judge classifies conflicts with higher type accuracy than the rules at no loss of precision; or the rubric scores show template drafts are rated below 3 on feasibility or evidence support for most hypotheses; or a workflow needs a loop, a tool or a human interrupt inside one run.

## Related documents

- ADR-011, ADR-020, ADR-022
- [Research Intelligence](../architecture/research-intelligence.md), [Metric Definitions](../research/metric-definitions.md) §8 and §9, [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) rule C7
