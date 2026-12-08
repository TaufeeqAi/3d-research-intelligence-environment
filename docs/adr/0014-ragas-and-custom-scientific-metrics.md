# ADR-014: RAGAS plus custom scientific metrics for evaluation

| Field | Value |
|---|---|
| ID | ADR-014 |
| Title | RAGAS plus custom scientific metrics for evaluation |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M0 Charter (definitions), M3–M4 (harness) |

## Context

AI quality must be a release gate separate from software tests. Generic RAG metrics (faithfulness, context precision and recall, answer relevance) are useful but do not measure what matters most here: whether a locator resolves, whether a number exactly matches its table cell, whether conditions were captured, and whether a citation actually supports its sentence. LLM-as-judge metrics are instruments with their own errors, not ground truth.

## Problem

Which evaluation framework and metrics gate changes to models, prompts, parsers, schemas, embeddings and retrieval settings?

## Decision

- Use **RAGAS** for generic RAG metrics as **one** component of evaluation.
- Implement **custom scientific metrics** in `evaluations/` and `backend/app/evaluation/`: locator resolution rate, numeric exact-match rate, condition capture rate, extraction precision and recall (claims, results, entities), citation support precision, retrieval recall@k / precision@k / MRR / nDCG, contradiction precision and recall, hypothesis rubric scores, and agent metrics (completion, retries, budget adherence).
- Metric definitions, annotation procedure and dataset splits are fixed in the [Benchmark Specification](../research/benchmark-specification.md) and [Metric Definitions](../research/metric-definitions.md) **before** any optimization against them.
- **Dev and held-out test splits are separate.** Prompt tuning uses dev only; reported numbers come from the held-out split.
- **Human annotation is the reference** for critical items (citation support, numeric accuracy, claim correctness). LLM judges are calibrated against human labels and reported with their agreement rate.
- Every evaluation run records model/provider/version, prompt version, schema version, embedding model, retrieval configuration, corpus and benchmark snapshot, metric definitions, raw results, uncertainty (e.g. bootstrap intervals) and comparison with the previous release.
- **Release gate:** any material change produces a versioned evaluation report. A drop in citation support, numeric accuracy or locator resolution beyond the agreed tolerance blocks merge without explicit sign-off, even if other metrics improve.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| RAGAS only | Misses locator, numeric and condition correctness, which are the core trust properties. |
| Custom metrics only | Re-implements well-understood generic metrics without benefit. |
| Other frameworks (e.g. DeepEval, TruLens) | Could replace the generic part later behind the same harness; no evidence they fit better now. |
| LLM-as-judge as the final authority | Not ground truth; can be gamed and drifts with judge model versions. |

## Consequences

**Positive**

- Changes that look better on relevance but worse on provenance are caught.
- Results are reproducible and comparable across releases.

**Negative / costs**

- Human annotation is a bottleneck and a cost; it must be planned from M0.
- Evaluation runs cost LLM tokens; CI runs a subset, full runs happen before release.

## Security implications

Benchmark data may include licensed paper content; annotations store references and source spans, not redistributed PDFs. Evaluation runs in an isolated environment with its own credentials.

## Operational implications

Evaluation reports are stored as versioned artifacts. Regression results are visible on a dashboard alongside operational metrics.

## Migration implications

Metric definition changes create a new metric version; historical results keep their original version and are not silently recomputed.

## Validation criteria

- [ ] Running the same evaluation twice on the same snapshot gives identical deterministic metrics and documented variance for model-judged ones.
- [ ] CI runs the evaluation subset on pull requests that touch prompts, extraction, parsing or retrieval.
- [ ] A seeded regression (a deliberately worse prompt) is detected and blocks merge in a test of the gate.
- [ ] LLM-judge agreement with human labels is measured and reported for each judged metric.

## Reconsider when

A metric is shown to be gamed or to disagree systematically with expert judgement, or a framework provides the custom metrics with less maintenance.

## Related documents

- [Benchmark Specification](../research/benchmark-specification.md)
- [Metric Definitions](../research/metric-definitions.md)
- ADR-010, ADR-013
