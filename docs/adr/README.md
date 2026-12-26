# Architecture Decision Records

| Field | Value |
|---|---|
| Document | ADR register |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Principal architecture |

An Architecture Decision Record (ADR) captures one consequential decision: the context, the choice made, the alternatives rejected and how we will know the decision is working. ADRs make decisions reviewable, keep the reasoning when people change, and stop settled questions from being reopened without new evidence.

## When an ADR is required

Write an ADR before implementing a change that affects any of the following:

- system boundaries (modules, processes, services, the API surface);
- canonical data (the scientific ontology, the PostgreSQL schema of canonical records, provenance rules);
- security or tenancy (identity, authorization, isolation, handling of untrusted content);
- workflow durability (jobs, checkpoints, retries, the outbox);
- retrieval strategy (indexes, fusion, reranking, graph or GraphRAG use);
- deployment topology (processes, environments, hosting model);
- a major infrastructure dependency (a new database, queue, index, orchestrator or managed service).

Governance rules from the [Architecture Charter](../architecture/architecture-charter.md) apply: no major infrastructure dependency and no scaling architecture change without an ADR citing workload or operational evidence.

Local implementation choices inside an accepted boundary (a helper library, an internal module layout, a UI component) do not need an ADR.

## Lifecycle

| Status | Meaning |
|---|---|
| **Proposed** | Drafted and open for review. Work may prototype against it but must not depend on it in production. |
| **Accepted** | Approved. Code must comply. |
| **Superseded** | Replaced by a later ADR. The header links to the replacement. The text is kept unchanged. |
| **Deprecated** | No longer applies, and nothing replaces it (for example, the component was removed). |
| **Rejected** | Considered and declined. Kept so the reasoning is not lost. |

Accepted ADRs are never edited in substance. A changed decision is a new ADR that supersedes the old one. Typos and broken links may be fixed in place.

## Numbering and file naming

- IDs are sequential and never reused: `ADR-001`, `ADR-002`, …
- Files are named `NNNN-kebab-case-title.md`, for example `0007-qdrant-vector-retrieval.md`.
- Start from [template.md](template.md). Every field in the template is required; write "None" rather than deleting a section.

## Review and approval

1. The author opens the ADR as `Proposed` in a pull request.
2. The owner of the affected domain (see the ownership table in the charter) reviews it. ADRs that affect security or tenancy also need the security architecture owner. ADRs that change retrieval, extraction or models also need the AI evaluation owner.
3. The principal architecture owner accepts or rejects it. On a solo or small team, one person may hold several roles, but each review checklist is still completed separately.
4. On acceptance, update the status in the file and in the register below in the same change.

## Register

All ADRs below are `Proposed`. ADR-001 to ADR-020 are dated 2026-12-08 and await approval as part of the M0 charter sign-off; the later ones give their date in the file.

| ID | Title | Status | Reconsider when |
|---|---|---|---|
| [ADR-001](0001-modular-monolith-with-workers.md) | Modular monolith with independently scalable workers | Proposed | Measured contention between modules, or independent release cadence becomes a bottleneck |
| [ADR-002](0002-shared-react-monorepo.md) | Shared React and TypeScript monorepo for web and desktop | Proposed | Web and desktop clients diverge in most screens |
| [ADR-003](0003-threejs-react-three-fiber-renderer.md) | Three.js with a compatible React Three Fiber release for 3D | Proposed | Usability studies show 3D gives no measured benefit over 2D for core tasks (§25: 3D vs 2D emphasis is task-dependent) |
| [ADR-004](0004-tauri-2-desktop-shell.md) | Tauri 2 as the desktop shell | Proposed | Required native capabilities cannot be expressed safely in Tauri's capability model |
| [ADR-005](0005-clean-hexagonal-backend-boundaries.md) | Clean / hexagonal architecture at backend module boundaries | Proposed | Boundary rules block a measured performance requirement |
| [ADR-006](0006-postgresql-canonical-database.md) | PostgreSQL as the canonical scientific database | Proposed | A canonical workload cannot meet its targets in PostgreSQL after tuning |
| [ADR-007](0007-qdrant-vector-retrieval.md) | Qdrant for dense, sparse and hybrid retrieval | Proposed | Benchmarks or operations favour a different engine (§25) |
| [ADR-008](0008-postgresql-graph-projection.md) | Graph projection stored in PostgreSQL initially | Proposed | Graph workloads justify another engine (§25), see ADR-009 |
| [ADR-009](0009-workload-driven-neo4j-migration.md) | Neo4j (or another graph engine) only when the workload requires it | Proposed | The triggers listed in the ADR are met |
| [ADR-010](0010-claim-evidence-provenance-model.md) | Claim–evidence provenance model | Proposed | An invariant cannot be enforced without unacceptable cost |
| [ADR-011](0011-langgraph-workflow-orchestration.md) | LangGraph for stateful AI workflow orchestration | Proposed | Workflow or runtime demands change materially (§25) |
| [ADR-012](0012-dedicated-persistent-checkpointer.md) | Dedicated persistent checkpointer for workflow state | Proposed | Checkpoint volume or latency breaches its budget |
| [ADR-013](0013-graphrag-as-derived-subsystem.md) | GraphRAG as a derived indexing and retrieval subsystem | Proposed | Evaluation identifies a superior approach (§25: modular adapter) |
| [ADR-014](0014-ragas-and-custom-scientific-metrics.md) | RAGAS plus custom scientific metrics for evaluation | Proposed | A metric is shown to be gamed or to disagree with expert judgement |
| [ADR-015](0015-opentelemetry-instrumentation.md) | OpenTelemetry for vendor-neutral instrumentation | Proposed | — (instrumentation standard; revisit only if the standard is abandoned) |
| [ADR-016](0016-prometheus-and-grafana-monitoring.md) | Prometheus, Grafana, Loki and Tempo for monitoring | Proposed | Operating the stack costs more than a managed backend at equal capability |
| [ADR-017](0017-enforced-tenant-aware-boundaries.md) | Enforced tenant-aware boundaries in every data path | Proposed | Customer requirements demand dedicated infrastructure (§25: shared vs isolated storage) |
| [ADR-018](0018-durable-jobs-and-transactional-outbox.md) | Durable jobs and a transactional outbox for asynchronous work | Proposed | Several independent consumers need replayable streams, or outbox throughput limits are measured |
| [ADR-019](0019-remote-connected-desktop-first.md) | Remote-connected desktop first; local engine later | Proposed | Offline or local-only processing becomes a requirement (§25) |
| [ADR-020](0020-sandboxed-parsing-and-untrusted-content.md) | Sandboxed parsing and an untrusted-content policy | Proposed | — (security baseline; revisit only to strengthen) |
| [ADR-021](0021-postgresql-stage-pipeline-for-ingestion.md) | A PostgreSQL-backed stage pipeline for ingestion | Proposed | Ingestion needs model-directed branching, or queue throughput becomes a measured bottleneck |
| [ADR-022](0022-bounded-pipeline-for-baseline-answering.md) | A bounded in-process pipeline for baseline question answering | Proposed | An answer needs more than one retrieval round, a human decision, a tool, or more time than a request should take |
| [ADR-023](0023-pdf-rendering-in-the-client.md) | Uploaded PDFs are drawn in the client with pdf.js | Proposed | A supported client cannot run pdf.js, or highlight placement errors exceed 1% of spans on the curated corpus |
| [ADR-024](0024-rule-based-routing-between-retrieval-paths.md) | Rule-based routing between retrieval paths | Proposed | The curated benchmark shows rules misroute a material share of questions |
| [ADR-025](0025-rules-propose-people-decide-in-research-intelligence.md) | Rules propose and people decide in research intelligence | Proposed | The contradiction set shows a model judge beats the rules at no loss of precision, or a workflow needs a loop, a tool or a human interrupt inside one run |
| [ADR-026](0026-tailwind-and-radix-for-the-web-design-system.md) | Tailwind CSS and Radix primitives for the web design system | Proposed | A requirement the shared components cannot meet without rewriting much of them |
| [ADR-027](0027-provider-keys-and-a-model-per-task.md) | Provider keys stored by organizations, and a model chosen per task | Proposed | A customer requires keys in their own key management service, or embeddings become selectable per workspace |
| [ADR-028](0028-research-map-scene-read-model-and-engine.md) | A bounded scene read model and an instanced, worker-laid-out research map | Proposed | A projection exceeds 50,000 nodes, the scene request exceeds one second at p95, or 5,000 nodes miss 30 FPS on reference hardware |
| [ADR-029](0029-desktop-connection-sign-in-and-updates.md) | Desktop server connection, OIDC sign-in and signed updates | Proposed | A customer's provider cannot register loopback redirects, offline use is required, or releases need access control |
| [ADR-030](0030-least-privilege-and-checks-at-the-point-of-use.md) | Least privilege for the runtime role, and boundary checks at the point of use | Proposed | The API and the workers get separate credentials, or a customer needs a dedicated database |
| [ADR-031](0031-governed-deletion-export-and-retention.md) | Delete through one audited path in the database, in steps that can be repeated | Proposed | A real deletion takes longer than a day, or legal review asks for periods or proof this design cannot give |
| [ADR-032](0032-encrypted-backup-sets-and-restore-drill.md) | Encrypted backup sets, restore and the restore drill | Proposed | A day of lost work is not acceptable, or the measured recovery time exceeds half of the target |
| [ADR-033](0033-self-hosted-monitoring-stack.md) | Self-hosted monitoring stack, enforced redaction and no debug capture | Proposed | The service is hosted, or running the stack takes more than half a day a month |
| [ADR-034](0034-request-limits-and-web-protection.md) | Request limits before the work, and a web server of our own for the web app | Proposed | People who use the app normally are refused, or a tenant needs limits of its own |
| [ADR-035](0035-api-tokens-for-programs-and-ending-sessions.md) | Personal API tokens for programs, and ending sessions on the server | Proposed | An organization runs integrations that no single person should own, or a provider sends no `auth_time` |
| [ADR-036](0036-kernel-isolation-for-the-parser-and-one-gate-for-model-calls.md) | Kernel isolation for the parser and one gate for model calls | Proposed | Shared hosts at scale, or a task that needs a tool |

Section references (§) in the table refer to the master implementation plan's "Reversible decisions" table.

## Related documents

- [Architecture Charter](../architecture/architecture-charter.md)
- [Scientific Ontology](../research/scientific-ontology.md)
- [Evidence and Citation Policy](../research/evidence-and-citation-policy.md)
- [Security and Data Governance](../security/security-and-data-governance.md)
