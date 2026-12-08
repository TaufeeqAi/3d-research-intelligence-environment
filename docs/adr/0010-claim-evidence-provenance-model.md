# ADR-010: Claim–evidence provenance model

| Field | Value |
|---|---|
| ID | ADR-010 |
| Title | Claim–evidence provenance model |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M2 Canonical data platform (verification behaviour in M3) |

## Context

The product's value depends on trust: every accepted scientific assertion must be checkable against its exact source. Common failure modes of AI literature tools are citations that do not support their sentence, numbers taken out of their experimental conditions, and model output treated as fact. The [Scientific Ontology](../research/scientific-ontology.md) and the [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) define the detailed model; this ADR records the architectural decision.

## Problem

How is the relationship between a scientific assertion and its source represented and enforced?

## Decision

- **Paper, paper version, document asset, parse run, evidence span and claim are distinct objects.** Evidence spans are immutable and anchored to a specific paper version, asset and parse run, with page, offsets or table cells, bounding boxes, exact text and a content hash (ontology §3.3).
- **Claims, research questions, results and relationships link to evidence** through link records carrying an evidence role (`support`, `refute`, `context`) and a verification status (ontology §3.4, §3.7).
- **Accepted** means `machine_verified` or `human_verified`. Only accepted items are displayed as facts; `proposed` items appear only in a review tray (ontology §5.2).
- **Verification is layered** (Evidence Policy §4–§6): deterministic locator resolution and normalized text and number matching always run in code; support verification (does the span support the proposition?) is a separate check whose verifier is recorded; human review is the highest level. An LLM never grades its own extraction.
- **Epistemic status** (`measured`, `author_reported`, `author_interpreted`, `system_inferred`, `human_asserted`) is separate from review status and is always visible.
- **Conditions travel with results and claims** through a shared `ConditionSet`, with `not_reported` as an explicit value.
- **Lineage**: every extracted item records its extraction run (model, provider, prompt, schema and parser versions). Reprocessing creates new items and supersedes old ones (I6).
- **Generated answers** cite evidence spans, never papers alone, LLM output or GraphRAG summaries (Evidence Policy §3, §7).
- Invariants I1–I14 are enforced in the database where feasible and always in the domain layer (ADR-005, ADR-006).

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Paper-level citations only | Cannot show which sentence or table cell supports a claim; numbers lose their context. |
| Evidence as a text field on the claim | Not resolvable, not verifiable, breaks when the paper version changes. |
| Trust model self-reported confidence | Not calibrated; explicitly ruled out (I11). |

## Consequences

**Positive**

- Every displayed fact can be opened at its exact source.
- Model, prompt and parser changes are auditable and reversible.

**Negative / costs**

- More tables and joins; extraction must emit locators, not just text.
- Precision is favoured over recall: some true items stay unverified until reviewed.

## Security implications

Evidence links never cross tenants (I5). Spans store short excerpts; full text stays in object storage under tenant-scoped access. Rights metadata on papers governs what may be displayed or exported.

## Operational implications

A production invariant check periodically confirms that every accepted item resolves (locator resolution rate is a monitored metric). Verification failures are tracked per parser and model version.

## Migration implications

Defined before any data exists (M2). Changes to verification rules version the verifier and re-run verification as a new run rather than editing existing link records.

## Validation criteria

- [ ] Inserting an accepted extracted item without verified support evidence fails (I1 test).
- [ ] 100% of accepted items in the benchmark corpus resolve to their source (automated check).
- [ ] Locator resolution ≥ 99% and citation support precision ≥ 95% on the curated benchmark before public release (provisional targets; definitions in the benchmark specification).
- [ ] An independent reviewer can verify the first vertical slice's answer against the original PDF.

## Reconsider when

An invariant cannot be enforced without unacceptable latency or storage cost; the replacement must keep the same guarantees.

## Related documents

- [Scientific Ontology](../research/scientific-ontology.md)
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) §3–§7
- ADR-005, ADR-006, ADR-014
