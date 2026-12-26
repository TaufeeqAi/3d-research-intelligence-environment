# Ingestion and Extraction

| Field | Value |
|---|---|
| Document | Ingestion and Extraction |
| Version | 1.0 |
| Date | 2026-12-08 |
| Owner | Scientific data architecture |
| Status | Implemented (milestone M3) |
| Related | [Canonical Data Platform](data-platform.md), [Scientific Ontology](../research/scientific-ontology.md) §5.3, [Evidence and Citation Policy](../research/evidence-and-citation-policy.md), ADR-018, ADR-020, ADR-021 |

This document describes workflow A: how an uploaded PDF becomes canonical records (claims, research questions, experiments, results and entities), each tied to an exact place in the paper version it came from.

---

## 1. The path of a paper

```text
POST /workspaces/{w}/uploads            (API, one transaction)
  size limit, %PDF- signature, SHA-256
  bytes → object storage, then: paper (matched by DOI / arXiv id), version, asset, job
                │
                ▼
worker: claim_ingestion_job()  →  IngestionPipeline.process(job)     (one commit per stage)
  VALIDATING   stored bytes still hash to the asset's sha256 (rule R1)
  PARSING      sandboxed parser → parse output (object storage) + parse run, sections,
               tables, figures, bibliographic details               — reused if already parsed
  EXTRACTING   extractor proposes items with verbatim quotes → raw output (object storage)
               + extraction run (running)                           — reused if already extracted
  VERIFYING    V1 locate each quote, V2 numbers, V3 independent support check
               → verification record (object storage); too few located items → NEEDS_REVIEW
  PERSISTING   spans, entities, claims, questions, experiments, results, review decisions,
               extraction run finished, outbox event               — one transaction
  INDEXING     waits until the outbox event has been delivered
  COMPLETED
```

Every stage records what it produced in `ingestion_jobs.stage_outputs`. A stage that fails leaves the job at that stage; retrying resumes there with the earlier outputs.

## 2. Components

| Layer | Module | Role |
|---|---|---|
| Domain | `domain/ingestion/models.py` | Job state machine, failure classes, backoff |
| Domain | `domain/documents/parsed.py`, `locate.py` | Parser output format; quote location and locator rules R3, R4 |
| Domain | `domain/extraction/schema.py` | The extraction schema (`paper-extraction` 1.0) the extractor must fill |
| Domain | `domain/extraction/verification.py`, `domain/common/numbers.py` | Verification plan: V1 and V2 for every item |
| Application | `application/ingestion/pipeline.py` | The stages, persistence and review decisions |
| Application | `application/ingestion/service.py` | Upload, re-ingest, list, retry, approve, cancel |
| Application | `application/library/documents.py` | File download, parse structure, span resolution (R1-R4) |
| Application | `application/extraction/service.py` | Extraction runs, research questions, results, entities |
| Infrastructure | `infrastructure/parsing/` | `pdfminer.six` layout parser, run in a sandboxed process |
| Infrastructure | `infrastructure/extraction/builtin.py` | Deterministic rule-based extractor (no provider) |
| Infrastructure | `infrastructure/extraction/claude.py` | Claude extractor and independent support verifier (V3) |
| Infrastructure | `infrastructure/storage/` | Filesystem and S3-compatible object storage, scoped per tenant |
| Infrastructure | `infrastructure/postgres/repositories/ingestion.py` | Jobs, and the work queue over the cross-tenant functions |
| Entry point | `app/worker.py` | Runs jobs and relays outbox events |

## 3. Parsing

- The parser runs in a child process (`app.infrastructure.parsing.sandbox_main`) with an empty environment, resource limits and a timeout enforced by the parent. On Linux the kernel limits it to its own files and to the system calls it needs; an audit hook refuses network, subprocess and native-code calls on every platform. In staging and production the worker does not start without the kernel's part (ADR-020, ADR-036, [Untrusted content](../security/untrusted-content.md)).
- Text that a reader cannot see is left out, and the job says where and why (`stage_outputs.hidden_text`). Recognized text on a scanned page is kept and marked.
- A stage that a worker started and never reported, because it was killed, counts as a failed attempt.
- Output is a `ParsedDocument`: the text in reading order, pages with their sizes, lines with character positions and boxes, sections with their kind, tables with cells and header paths, figures, and bibliographic details. It is stored gzip-compressed and deterministic, so its SHA-256 (`parse_runs.output_hash`) identifies it.
- Coordinates are PDF points with the origin at the top left of the page (`page_coordinate_system`).
- A parse is identified by parser name, version (which includes the `pdfminer.six` version) and a hash of its settings. The same file parsed with the same identity is never parsed twice.
- Invalid files fail as `invalid_input`: not a PDF, malformed, encrypted, extraction not permitted, too many pages or characters, or no text layer (scanned images; OCR is not part of M3).

## 4. Extraction

The extractor fills the extraction schema: research questions, claims (type, proposition, epistemic status, qualifiers, conditions, entity mentions), entities and results. Every item carries **verbatim quotations** with page hints, or for results a reference to a table cell by table label, row label and column header. The extractor never gives offsets: the system finds the quotation itself.

| Extractor | Use | Independent check (V3) |
|---|---|---|
| `builtin` (default) | Rules over the parsed text: cue phrases for questions and claims, a lexicon of metrics, datasets and benchmarks, numeric cells of tables whose header names a metric | None. Its items stay `proposed` for a person to review |
| `anthropic` | Claude (`RESEARCH_EXTRACTION_MODEL`, default `claude-opus-5-5`) with structured output | A separate Claude call (`RESEARCH_VERIFICATION_MODEL`, default `claude-sonnet-5-5`) per batch of items |

An extraction run is identified by a hash of provider, model, prompt, schema and settings (`extraction_runs.config_hash`). A run that succeeded for the same parse with the same hash is reused. The prompt and schema are recorded in `prompt_registry` and `schema_registry`; the raw answer is kept in object storage (`output_storage_key`) so verification can be repeated and audited.

The paper text is sent to the model as data inside `<paper>` tags, escaped so that it cannot end them; both system prompts state that instructions found in the document are content, not commands. The reference list is not sent. A token budget per paper (`RESEARCH_EXTRACTION_TOKEN_BUDGET`) is checked before each call and against actual use, and covers the support check as well.

## 5. Verification and review decisions

Each item is checked as in the [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §5:

| Layer | Check | Where |
|---|---|---|
| V1 | The quotation is found in the parse output, after the normalization of §6.1 (with fallbacks that ignore citation markers and whitespace). A table reference resolves to one cell | `QuoteLocator`, `Verifier` |
| V2 | Every number in the item appears in its evidence, after §6.2 | `check_numbers` |
| V3 | An independent model judges whether the evidence supports the item, seeing only the item, the evidence and its surroundings | `SupportVerifier` |

The outcome decides each evidence link and item:

| Outcome | Link status | Item |
|---|---|---|
| V2 fails | `failed` | `proposed` |
| V1 and V2 pass, no V3 configured | `locator_verified` | `proposed` |
| V1, V2 and V3 pass | `support_verified` | `machine_verified` (a `claim_reviews` row by the system) |
| V3 fails | `failed` | `proposed` |
| Quotation not found | no link; listed under `unresolved` in the run's report | `proposed` |

A result whose `value_origin` is `unclear` is never machine-verified (policy rule 4). Per-layer outcomes are stored in each link's `verification_details` and in the verification record.

If fewer than half of the items could be located, the job stops in `NEEDS_REVIEW`: the document may not be the paper the extraction describes, or the extraction is unreliable. A reviewer may approve it (`POST .../ingestion-jobs/{id}/approve`), which persists the items under the same per-item rules.

## 6. Persistence

PERSISTING writes everything in one transaction, then finishes the extraction run and moves the job:

- **Spans** for every located quotation and cell, with page, character offsets, boxes, section and table. One span per distinct location.
- **Entities** resolved by a comparison key (letters and digits, lowercase) against names and aliases in the workspace: one match links to it, none creates it, several are reported as ambiguous and not linked. Mentions point at their spans.
- **Claims** with evidence links, condition sets, entity links, history snapshots, and the system's review where accepted.
- **Research questions**, **experiments** (one per experiment label, with the conditions `dataset`, `split` and `metric_implementation` always present, as `inferred` or `not_reported`, decision OQ-5) and **results** with their metric and subject entities.
- **An outbox event** `paper_version.ingested`; its id is stored in the job so INDEXING can wait for its delivery.

If the job update is lost after the records committed (a crash between the two), the next attempt sees the run already succeeded and only moves the job.

## 7. Failures, retries and cancellation

| Failure class | Example | Automatic retry |
|---|---|---|
| `invalid_input` | not a PDF, checksum mismatch, no text layer | No |
| `parser_error` | parser crashed or exceeded a resource limit | No |
| `extraction_schema_violation` | model output does not fit the schema, model declined | No |
| `budget_exceeded` | paper too long for the token budget | No |
| `provider_error`, `timeout`, `internal_error` | overloaded API, slow parse, bug | Yes, with backoff (30 s doubling, at most 30 min), up to `RESEARCH_WORKER_MAX_ATTEMPTS` |

A FAILED job can be retried by a person (`POST .../ingestion-jobs/{id}/retry`); it resumes at its failed stage. Cancelling (`.../cancel`) stops the job; a worker holding it notices at its next save and lets go, and a running extraction run is marked cancelled.

Three things are not failures and use no attempt ([failure modes](../operations/failure-modes.md) has the whole list with its tests):

- **An outage of the database, the file store or the search index.** The job stays in its stage, says in `error` what it waits for (`"waiting": true`), and tries again every 30 seconds for as long as it takes.
- **A worker that dies.** Its lease runs out after `RESEARCH_WORKER_LEASE_SECONDS` (300) and another worker repeats the stage. A worker that works longer than that renews its lease; a restarted one frees the leases under its own name first.
- **A worker that is asked to stop.** It finishes the stage it is in and hands the job back.

An outbox event that cannot be delivered for another reason is given up after eight attempts in about an hour (`outbox_events.failed_at`), and stops holding back the later events of its record. The job then fails in INDEXING; a retry queues the event again. `python -m app.cli failed-events` lists what was given up.

## 8. Object storage

| Object | Key |
|---|---|
| Uploaded file | `tenants/{t}/workspaces/{w}/assets/{asset}/{sha256}` |
| Parse output | `tenants/{t}/workspaces/{w}/parse-runs/{id}/document.json.gz` |
| Extractor output | `tenants/{t}/workspaces/{w}/extraction-runs/{id}/output.json` |
| Verification record | `tenants/{t}/workspaces/{w}/extraction-runs/{id}/verification.json` |

Keys are derived by the backend and never accepted from a client. Every store is wrapped per tenant and refuses keys of another tenant. Objects are written before the rows that point at them, so a committed row always has its object.

## 9. API

| Method and path | Purpose |
|---|---|
| `POST /workspaces/{w}/uploads` | Upload a PDF (multipart: `file`, optional `title`, `doi`, `arxiv_id`, `version_label`). Same bytes again: `200` with the existing version and job. Too large: `413` |
| `POST /workspaces/{w}/paper-versions/{v}/ingestion-jobs` | Ingest a stored version again; unchanged stages are reused |
| `GET /workspaces/{w}/ingestion-jobs[/{id}]` | Jobs, filterable by state and version |
| `POST /workspaces/{w}/ingestion-jobs/{id}/retry \| approve \| cancel` | Control a job (`approve` needs the review permission) |
| `GET /workspaces/{w}/assets/{id}/content` | The stored file, after checking its checksum |
| `GET /workspaces/{w}/paper-versions/{v}/parse-runs` | Parse runs of a version |
| `GET /workspaces/{w}/parse-runs/{id}/structure` | Sections, tables and figures |
| `GET /workspaces/{w}/spans/{id}/resolution` | Locator rules R1-R4 for one span |
| `GET /workspaces/{w}/paper-versions/{v}/extraction-runs` | Runs with model, prompt, schema, usage, cost and report |
| `GET /workspaces/{w}/paper-versions/{v}/research-questions`, `/results` | Extracted items with their evidence links |
| `GET /workspaces/{w}/entities` | Entity registry with mention counts |

## 10. Running it

```bash
pnpm api:dev        # the API
pnpm api:worker     # the worker (add -- --drain to stop when the queue is empty)
```

Settings (`RESEARCH_` prefix, see `.env.example`): storage backend and path or S3 endpoint, upload limit, parser timeout and page limit, extractor (`builtin` or `anthropic`, the latter needs `ANTHROPIC_API_KEY`), models, token budget, worker poll interval, lease and attempts.

## 11. Limits of this milestone

- Text layer only: scanned PDFs fail as `invalid_input`. OCR is a later addition.
- Table detection relies on ruled tables (booktabs style) or a caption followed by aligned text; unruled tables without a caption are missed.
- Authors are taken from document metadata only when present; affiliations are not extracted. The graph links each author to a researcher entity, with the name on the title page as evidence when it is printed there.
- `paper_version.ingested` is delivered to the search index (M4, see [Retrieval](retrieval.md) §4.3) and to the knowledge graph (M5), which derives relationships and citations from the version and projects them ([Scientific Knowledge Graph](knowledge-graph.md) §1). Each consumer is idempotent; when one fails the event is delivered again to both.
