# ADR-020: Sandboxed parsing and an untrusted-content policy

| Field | Value |
|---|---|
| ID | ADR-020 |
| Title | Sandboxed parsing and an untrusted-content policy |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M3 Ingestion and extraction (baseline), M11 (adversarial testing) |

## Context

Users upload PDFs and supplementary files from anywhere. Malicious files can exploit parser vulnerabilities or exhaust resources. Document text is fed to LLMs, so it can carry prompt injection ("ignore previous instructions…") that tries to change extraction output, exfiltrate data or trigger tools. Parsed text also ends up in the UI.

## Problem

How are untrusted documents parsed safely, and how is their content kept from acting as instructions?

## Decision

**Parsing isolation**

- Parsers run in an **isolated sandbox** (a separate container or process) with: **no network access**, CPU, memory, time and output-size limits, a read-only input file, a single writable output directory, a non-root user and a minimal image.
- Files are validated before parsing: media type by content (magic bytes), size and page limits (configurable), checksum, and rejection of encrypted or malformed files with a recorded `invalid_input` failure.
- Each parse is recorded as a `parse_run` with parser name, version and configuration hash.

**Untrusted-content policy**

- All document content (text, tables, captions, metadata, references) is **data, never instructions**. Prompts place it in clearly delimited data sections, and system instructions state that it must not be followed.
- LLM outputs from document-processing workflows are **schema-validated** (structured output) and verified against the source (ADR-010). Output that fails validation is discarded or routed to review.
- Ingestion and research workflows get **no side-effecting tools**: no network calls chosen by the model, no database writes except through application services with fixed schemas, no administrative capabilities (ADR-011).
- Rendered document text in the UI is escaped; no HTML or script from documents is executed.
- Document metadata (titles, author names) is treated the same way as body text.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Parse in the main worker process | A parser exploit or resource bomb would compromise or stall the worker. |
| Rely on prompt wording alone against injection | Insufficient; tool restrictions, schema validation and source verification are the real controls. |
| Strip all "instruction-like" text from documents | Unreliable and would corrupt scientific content; detection may be added as a signal, not as the control. |

## Consequences

**Positive**

- Parser compromise is contained; injection has a small blast radius.

**Negative / costs**

- Sandbox startup adds latency per document; pooling may be needed.
- Some legitimate files (very large, encrypted) are rejected and need a user-facing explanation.

## Security implications

This is a core control for the threats "prompt injection in PDFs" and "malicious supplementary files" in [Security and Data Governance](../security/security-and-data-governance.md). Parser and dependency vulnerabilities are tracked through SBOM and scanning.

## Operational implications

Monitor parser failures by class and version; alert on spikes (possible malicious batch or parser regression). Sandbox resource limits are tuned from measured distributions of the benchmark corpus.

## Migration implications

Introduced with the first parser in M3. Changing parsers keeps the same sandbox contract (input file → output directory).

## Validation criteria

- [x] A test proves the parser sandbox cannot open network connections.
- [x] Resource-bomb fixtures (huge page counts, decompression bombs, deeply nested objects) fail within limits without affecting other jobs.
- [x] A prompt-injection test set of crafted PDFs does not change extraction outputs beyond the injected document's own items, does not trigger tool calls, and does not leak other documents' content.
- [x] Document text containing HTML or script renders inert in the UI (frontend test).

## Reconsider when

Only to strengthen the controls (for example, moving to microVM isolation if container isolation is judged insufficient).

## Related documents

- [Security and Data Governance](../security/security-and-data-governance.md)
- ADR-010, ADR-011, ADR-017
- [ADR-036](0036-kernel-isolation-for-the-parser-and-one-gate-for-model-calls.md), which strengthens this decision, and [Untrusted content](../security/untrusted-content.md), which describes the result
