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

## Running the retrieval comparison

Configurations A (keyword), B (dense), C (hybrid) and D (hybrid with graph leads) of the benchmark specification §8 are run by an operator command against a project whose papers are ingested, indexed and in the knowledge graph:

```bash
cd backend
uv run python -m app.cli evaluate-retrieval --tenant-id … --workspace-id … --project-id … \
    --questions ../evaluations/golden_questions/dev --split dev --output report.json
```

Gold paper versions are matched to stored versions by the SHA-256 in `content_hash`. The run is stored in `evaluation_runs`. How spans are aligned and scored is described in [`docs/architecture/retrieval.md`](../docs/architecture/retrieval.md) §10.

The only questions that exist today are two synthetic fixtures for the test suite: `backend/tests/data/retrieval_benchmark` (eleven questions over two papers) and `backend/tests/data/graph_benchmark` (five relational questions over six papers, three of them about citations). They check the evaluation code and the graph retrieval mechanism and are not a benchmark; no question file has been added to this folder yet. What they measured is in [`docs/architecture/retrieval.md`](../docs/architecture/retrieval.md) §10.1 and [`docs/architecture/knowledge-graph.md`](../docs/architecture/knowledge-graph.md) §13.

## Rules

- **No PDFs in this folder.** The corpus manifest records identifiers and content hashes; documents live in private object storage.
- **The `test` split is restricted.** Its item files are not stored in the main repository. Only the evaluation owner and its annotators have access; engineers see aggregate scores.
- **Every file validates against its schema** before it enters a benchmark version.
- **Every annotation records the guideline version** it was made under.
- **Benchmark versions are immutable snapshots.** Corrections create a new version with a changelog entry.
