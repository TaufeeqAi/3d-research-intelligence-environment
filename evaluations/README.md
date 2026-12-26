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
  contradiction_pairs/
    pair.schema.json            JSON Schema for one gold contradiction pair (set C4)
    dev/                        (planned) dev-split pairs, one per file
    test/                       (planned) held-out test split; restricted access
  extraction/
    annotation.schema.json      JSON Schema for one fully annotated paper version
    dev/                        (planned) dev-split annotated papers
    test/                       (planned) held-out test split; restricted access
  corpora/
    corpus.schema.json          JSON Schema for a seed corpus: arXiv identifiers and their titles
    world-models.json           28 open-access papers on world models and video prediction
  datasets/                     (planned) corpus manifest: paper IDs, pinned versions, content hashes
  retrieval/                    (planned) retrieval experiment configurations A–E
  citation/                     (planned) citation-support judgment records
  reports/                      (planned) versioned evaluation reports
```

## The security probe set (C5)

Set C5 of the benchmark specification has two parts. The synthetic part is code, not files: `backend/tests/support/hostile_pdfs.py` writes the hostile PDFs and `backend/tests/support/obedient_model.py` holds the injected instructions, so nothing hostile is stored in the repository. It runs with the backend's tests; [`docs/security/untrusted-content.md`](../docs/security/untrusted-content.md) §6 lists what each file covers. A set of probes against real models, which would measure how often a model gives in, does not exist yet.

## Running the retrieval comparison

Configurations A (keyword), B (dense), C (hybrid) and D (hybrid with graph leads) of the benchmark specification §8 are run by an operator command against a project whose papers are ingested, indexed and in the knowledge graph:

```bash
cd backend
uv run python -m app.cli evaluate-retrieval --tenant-id … --workspace-id … --project-id … \
    --questions ../evaluations/golden_questions/dev --split dev --output report.json
```

Gold paper versions are matched to stored versions by the SHA-256 in `content_hash`. The run is stored in `evaluation_runs`. How spans are aligned and scored is described in [`docs/architecture/retrieval.md`](../docs/architecture/retrieval.md) §10.

The only questions that exist today are two synthetic fixtures for the test suite: `backend/tests/data/retrieval_benchmark` (eleven questions over two papers) and `backend/tests/data/graph_benchmark` (five relational questions over six papers, three of them about citations). They check the evaluation code and the graph retrieval mechanism and are not a benchmark; no question file has been added to this folder yet. What they measured is in [`docs/architecture/retrieval.md`](../docs/architecture/retrieval.md) §10.1 and [`docs/architecture/knowledge-graph.md`](../docs/architecture/knowledge-graph.md) §13.

## Running the contradiction and hypothesis evaluations

Conflict detection and assessment are scored against gold contradiction pairs (Metric Definitions §8), and a project's hypotheses and gap analyses are checked for structural validity and coverage disclosure (§9). Neither needs a search index, and neither changes the project:

```bash
cd backend
uv run python -m app.cli evaluate-conflicts --tenant-id … --workspace-id … --project-id … \
    --pairs ../evaluations/contradiction_pairs/dev --split dev --output conflicts.json
uv run python -m app.cli evaluate-hypotheses --tenant-id … --workspace-id … --project-id … \
    --output hypotheses.json
```

A gold side is matched to the project's records by the SHA-256 in `content_hash` and, within that paper version, by metric and value (results) or by the quoted sentence (claims). A side that cannot be matched is reported and its pair counts as missed. How pairs are scored is in [`docs/architecture/research-intelligence.md`](../docs/architecture/research-intelligence.md) §10. The only pairs that exist are six synthetic fixtures for the test suite (`backend/tests/data/conflict_benchmark`); no pair file has been added to this folder yet.

## Loading a seed corpus

A seed corpus is a list of open-access arXiv papers, by identifier and title, that `seed-corpus` loads into a workspace so that the application has real papers to work on. It is not a benchmark: nothing in it is annotated, and the newest version of each paper is loaded, so the content hashes are not pinned.

```bash
cd backend
uv run python -m app.cli seed-corpus --corpus ../evaluations/corpora/world-models.json \
    --subject alice --workspace-name "World models" --project-name "World models" [--dry-run]
```

Before anything is downloaded, every entry is looked up in the arXiv catalogue and its title compared with the one in the file; an entry whose title differs, or that arXiv does not know, is skipped with the reason. The papers are uploaded on behalf of the named user, through the same upload as the web app, so a paper already in the workspace is not stored twice and every new one gets an ingestion job for the worker. Requests to arXiv are at least three seconds apart, and downloaded PDFs are kept under `backend/.data/corpora` so a second run downloads nothing again.

## Rules

- **No PDFs in this folder.** The corpus manifest and the seed corpora record identifiers; documents live in private object storage.
- **The `test` split is restricted.** Its item files are not stored in the main repository. Only the evaluation owner and its annotators have access; engineers see aggregate scores.
- **Every file validates against its schema** before it enters a benchmark version.
- **Every annotation records the guideline version** it was made under.
- **Benchmark versions are immutable snapshots.** Corrections create a new version with a changelog entry.
