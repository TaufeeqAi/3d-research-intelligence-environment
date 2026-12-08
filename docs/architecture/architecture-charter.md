# Architecture Charter

| Field | Value |
|---|---|
| Document | Architecture Charter |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Principal architecture |
| Status | Proposed |
| Related | [ADR register](../adr/README.md), [Scientific Ontology](../research/scientific-ontology.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md), [Security and Data Governance](../security/security-and-data-governance.md), [PRD](../product/product-requirements.md) |

This charter states the architectural thesis, the principles that are not negotiable, the system boundaries, who decides what, and the milestones the system is built in. Individual decisions are recorded as ADRs in [`docs/adr`](../adr/README.md).

---

## 1. Architectural thesis

> The canonical scientific evidence model is the source of truth. The graph, the vector index, agent workflows, reports and visualizations are derived capabilities that operate on that model.

Consequences:

- A generated LLM answer is not a scientific record.
- A graph edge is not automatically an established scientific fact.
- A vector index is not the authoritative document repository.
- A GraphRAG community summary is a navigation and retrieval aid, not primary evidence.
- Spatial proximity in a 2D or 3D view is not a scientific relationship.
- Every consequential scientific assertion keeps its evidence, scope, conditions and verification status.

## 2. Non-negotiable principles

1. Evidence provenance is mandatory for accepted extracted items.
2. Paper, paper version, claim, evidence, experiment and result are distinct domain objects.
3. PostgreSQL owns canonical scientific records.
4. Vector and graph indexes are derived projections and must be rebuildable.
5. Relationships carry supporting evidence or an explicit inference designation.
6. LLM output is a proposal until validated under the Evidence Policy.
7. Agent execution is bounded, observable, resumable and auditable.
8. Gap analysis includes a corpus-coverage record and a counterevidence search.
9. The 3D interface is never the only path to any information.
10. Security and tenant isolation shape the data design from the first migration.
11. Material AI changes require a benchmark evaluation before release.
12. Infrastructure complexity must be justified by measured workload or operational need.

**Priority order when principles conflict:** scientific validity → provenance → reproducibility → security → reliability → interpretability → usability → performance → scale.

## 3. Sources of truth

| Store | Responsibility | Rebuildable from |
|---|---|---|
| PostgreSQL | Canonical scientific records, transactional state, outbox | Backups only (it is the source) |
| Object storage | Original document bytes, parse outputs, extracted assets | Backups only |
| Vector index (Qdrant) | Dense and sparse search indexes | PostgreSQL + object storage |
| Graph projection (`kg_nodes`, `kg_edges`) and GraphRAG artifacts | Derived relationships, communities, summaries | PostgreSQL |
| Redis | Ephemeral cache and coordination | Nothing needed; may be emptied |
| Workflow checkpointer | Execution state of running workflows | Not rebuilt; runs are resumed or restarted |

Updates to derived stores go through a **transactional outbox**: the canonical write and an outbox event commit in one PostgreSQL transaction, and a worker applies the event to the derived stores and records the projection version (ADR-018). Reconciliation jobs and full rebuilds are first-class tools, not emergency scripts.

## 4. Logical architecture

```text
CLIENTS
  React + TypeScript web application
  Tauri desktop shell around the same application
        │  generated TypeScript client (from versioned OpenAPI)
        ▼
APPLICATION LAYER
  FastAPI API process            Worker processes (ingestion, research, evaluation, maintenance)
        └───────────────┬────────────────┘
                        ▼
APPLICATION SERVICES (use cases)          LangGraph workflows call these services
                        ▼
DOMAIN (pure Python: entities, value objects, invariants, ports)
                        ▼
INFRASTRUCTURE ADAPTERS
  PostgreSQL │ Qdrant │ Redis │ Object storage │ Workflow checkpointer │ LLM providers │ Parsers

CROSS-CUTTING
  Authentication and authorization │ Audit │ Secrets │ Policy enforcement │ OpenTelemetry
```

## 5. Boundary rules

These rules are checked automatically in CI wherever a tool can check them.

| Rule | Check |
|---|---|
| Domain code imports no framework or infrastructure library (FastAPI, SQLAlchemy, Qdrant client, LangGraph, LLM SDKs). | Import-linting contract |
| API handlers contain no scientific business logic; they translate requests to application-service calls. | Code review + import contract |
| Workflow nodes call application services; they do not issue database queries directly. | Import contract |
| Infrastructure adapters implement ports defined in the domain or application layer. | Code review |
| Canonical records are never stored in workflow conversation memory. | Code review + tests |
| Every asynchronous job has a documented idempotency key. | Job registry review |
| API contracts are versioned; TypeScript types are generated, never hand-written. | CI check that generated types are current |
| The 3D scene package receives data objects and emits interaction events; it never owns scientific state. | Package dependency rules |

## 6. Decision ownership

| Domain | Owner |
|---|---|
| Cross-system architecture, major ADRs | Principal architecture |
| Backend boundaries and API contracts | Backend/platform architecture |
| Ontology and provenance | Scientific data architecture |
| Extraction and agent workflows | AI architecture |
| Retrieval and GraphRAG | AI retrieval architecture |
| Web application and design system | Frontend architecture |
| 3D scene and spatial interaction | Visualization engineering |
| Desktop shell and native integration | Desktop engineering |
| Identity, tenancy, threat model | Security architecture |
| Benchmarks and quality gates | AI evaluation engineering |
| Telemetry, service levels, operations | Platform/SRE |

In a small team one person holds several roles, but each role's review checklist is still applied separately. The principal architect owns coherence and consequential boundary decisions, not every local implementation choice.

## 7. Governance rules

1. No major infrastructure dependency without an ADR.
2. No new LLM workflow without an evaluation plan.
3. No accepted scientific claim without traceable evidence.
4. No graph relationship without provenance or an explicit inference designation.
5. No retrieval or extraction change without a regression run.
6. No tenant data access without backend authorization.
7. No production deployment without monitoring and rollback.
8. No desktop native permission without a documented use case.
9. No scaling architecture change without workload or operational evidence.
10. No research-gap assertion without a counterevidence search and a corpus-scope disclosure.

**ADR policy.** An ADR is required for any change that affects system boundaries, canonical data, security or tenancy, workflow durability, retrieval strategy, deployment topology or a major infrastructure dependency. See the [ADR register](../adr/README.md) for the process and template.

## 8. Milestones

The system is built in thirteen milestones grouped into four programs. Each milestone ends with an exit gate that must pass before dependent work is considered done. Milestones are not strictly sequential: frontend and infrastructure work proceed in parallel once contracts are stable.

| ID | Milestone | Program | Exit gate |
|---|---|---|---|
| **M0** | Charter and research requirements | Scientific foundation | Ontology, user journeys, corpus, annotation procedure and provenance rules approved (§10) |
| **M1** | Engineering foundation | Scientific foundation | A new developer can install, run, test and build the web and desktop shells from documented instructions |
| **M2** | Canonical data platform | Scientific foundation | A paper can be registered, versioned and represented with claims and evidence without any LLM |
| **M3** | Ingestion and extraction | Research intelligence | Repeated ingestion creates no duplicates; accepted items resolve to the correct version and location; failed stages retry on their own |
| **M4** | Retrieval and baseline RAG | Research intelligence | Single-paper and cross-paper questions return evidence-grounded answers, measured on the benchmark |
| **M5** | Scientific knowledge graph | Research intelligence | Edges keep provenance; projections rebuild; traversal is tenant-isolated; graph retrieval improves at least one measured relational task |
| **M6** | GraphRAG | Research intelligence | Measurable benefit on corpus-level or multi-hop questions, and never required for simple questions; otherwise not shipped |
| **M7** | Advanced research intelligence | Research intelligence | Hypotheses disclose search scope, keep evidence and counterevidence, and have falsifiable predictions and review status |
| **M8** | Web research workspace | Research experience | Every core journey can be completed without 3D |
| **M9** | 3D visualization | Research experience | Every visual relation resolves to evidence; usability and performance tested; no degradation of research tasks |
| **M10** | Desktop application | Research experience | Feature parity for core tasks, secure permissions, reliable installation and updates |
| **M11** | Security and reliability hardening | Enterprise operations | Threat model reviewed, isolation tests pass, scanning in place, restore demonstrated, critical failures tested |
| **M12** | Production readiness and scale | Enterprise operations | Reproducible deployment, tested rollback, documented capacity and cost, measured service levels, assigned operational ownership |

### Dependencies

```text
M0 → M1 → M2 → M3 ─┬─ M4
                   └─ M5 ── M6
M4 + M5 (+ M6 where justified) → M7
M2 + M3 + M4 → M8
M5 + M8 → M9
M8 → M10
M1/M2/M3 foundations + continuing security work → M11
M9 + M10 + M11 → M12
```

### Recommended execution order

1. M0 → M1 → M2, done thoroughly: every later milestone depends on the data model.
2. A thin end-to-end slice through M3, M4 and M8 for a single PDF: upload, register, parse, extract, verify, persist, index, ask, answer with a working source link.
3. Widen M3 and M4, then M5, and apply the minimum of M11 (identity, isolation tests, upload limits, injection test set) before any external user.
4. M6 only if its benchmark gate is met; then M7.
5. Full M8, then M9 and M10.
6. Full M11, then M12.

## 9. Definition of done

A feature is complete only when it meets every applicable row.

| Concern | Done when |
|---|---|
| Functionality | Acceptance criteria pass |
| Domain integrity | Ontology invariants respected |
| Provenance | Outputs trace to sources |
| Security | Authorization and tenant checks pass, including negative tests |
| Reliability | Retries and failure handling tested |
| Data integrity | Migrations and consistency validated |
| Observability | Errors and execution stages are traceable |
| Performance | The defined budget is met |
| Testing | Unit, integration and end-to-end tests pass |
| Documentation | Interfaces and operational behaviour documented |
| Deployment | Reproducible build and release process |
| Evaluation | Applicable benchmarks pass the release gate |

## 10. Charter sign-off (M0 exit gate)

M0 is complete when each item below is approved by its owner.

| Item | Document | Owner | Approved |
|---|---|---|---|
| Product requirements and user journeys | [PRD](../product/product-requirements.md) | Product | ☐ |
| Domain scope, condition vocabulary, comparability rules | [Domain Specification](../research/domain-specification.md) | Scientific data architecture + domain reviewers | ☐ |
| Scientific ontology and invariants | [Scientific Ontology](../research/scientific-ontology.md) | Scientific data architecture | ☐ |
| Evidence and citation rules | [Evidence and Citation Policy](../research/evidence-and-citation-policy.md) | Scientific data + AI architecture | ☐ |
| Pilot corpus | [Corpus Selection](../research/corpus-selection.md) | Domain reviewers | ☐ |
| Benchmark, annotation procedure and metric definitions | [Benchmark Specification](../research/benchmark-specification.md), [Annotation Guideline](../research/annotation-guideline.md), [Metric Definitions](../research/metric-definitions.md) | AI evaluation engineering | ☐ |
| Security requirements and data governance | [Security and Data Governance](../security/security-and-data-governance.md) | Security architecture | ☐ |
| Initial ADRs | [ADR register](../adr/README.md) | Principal architecture | ☐ |

## 11. Reversible decisions

| Question | Initial choice | Reconsider when |
|---|---|---|
| PostgreSQL graph tables vs a graph database | PostgreSQL | Measured graph workloads miss targets |
| Qdrant vs another vector system | Qdrant | Benchmarks or operations favour a change |
| LangGraph vs another orchestrator | LangGraph | Workflow or runtime needs change materially |
| GraphRAG implementation | Modular adapter | Evaluation identifies a better approach |
| Hosted vs local inference | Provider abstraction | Privacy, latency or cost require it |
| Shared vs isolated tenant storage | Shared with enforced isolation | Customer requirements demand dedicated infrastructure |
| Remote vs bundled desktop backend | Remote first | Offline or local processing becomes required |
| 3D vs 2D emphasis | Task-dependent | Usability studies show a measured benefit |

Stable boundaries, replaceable implementations.
