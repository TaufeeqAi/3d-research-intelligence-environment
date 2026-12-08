# Evaluations

This folder holds the benchmark data and the machine-readable schemas used to evaluate scientific quality. The rules for what goes in here, and how it is used, are in the docs:

| Topic | Document |
|---|---|
| What the benchmark contains, splits, versioning, release gate | [`docs/research/benchmark-specification.md`](../docs/research/benchmark-specification.md) |
| How to annotate papers and questions | [`docs/research/annotation-guideline.md`](../docs/research/annotation-guideline.md) |
| How every metric is computed | [`docs/research/metric-definitions.md`](../docs/research/metric-definitions.md) |
| Object and field vocabulary | [`docs/research/scientific-ontology.md`](../docs/research/scientific-ontology.md) |

## Layout

```text
evaluations/
  golden_questions/
    question.schema.json        JSON Schema for one gold research question
    dev/                        (planned) dev-split question files, one per question
    test/                       (planned) held-out test split; restricted access
  extraction/
    annotation.schema.json      JSON Schema for one fully annotated paper version
    dev/                        (planned) dev-split annotated papers
    test/                       (planned) held-out test split; restricted access
  datasets/                     (planned) corpus manifest: paper IDs, pinned versions, content hashes
  retrieval/                    (planned) retrieval experiment configurations A–E
  citation/                     (planned) citation-support judgment records
  reports/                      (planned) versioned evaluation reports
```

## Rules

- **No PDFs in this folder.** The corpus manifest records identifiers and content hashes; documents live in private object storage.
- **The `test` split is restricted.** Its item files are not stored in the main repository. Only the evaluation owner and its annotators have access; engineers see aggregate scores.
- **Every file validates against its schema** before it enters a benchmark version.
- **Every annotation records the guideline version** it was made under.
- **Benchmark versions are immutable snapshots.** Corrections create a new version with a changelog entry.
