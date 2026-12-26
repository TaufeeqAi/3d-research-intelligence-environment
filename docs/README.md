# Documentation

The documents in the first table are the **M0 charter** and are in **Proposed** status until signed off (see [Architecture Charter §10](architecture/architecture-charter.md#10-charter-sign-off-m0-exit-gate)).

| Document | Purpose |
|---|---|
| [Product Requirements](product/product-requirements.md) | Users, journeys, functional and non-functional requirements, success measures, MVP boundary, non-goals |
| [Architecture Charter](architecture/architecture-charter.md) | Thesis, principles, sources of truth, boundary rules, ownership, governance, milestones M0–M12, definition of done |
| [Scientific Ontology](research/scientific-ontology.md) | Canonical objects, fields, status vocabularies, lifecycles and invariants |
| [Evidence and Citation Policy](research/evidence-and-citation-policy.md) | What counts as evidence, locator resolution, verification layers, normalization, citation rules, display rules |
| [Domain Specification](research/domain-specification.md) | Predictive video world models: scope, glossary, condition vocabulary, comparability rules, reporting pitfalls |
| [Corpus Selection](research/corpus-selection.md) | Selection criteria, composition targets, candidate long-list, intake procedure |
| [Benchmark Specification](research/benchmark-specification.md) | Gold questions, extraction gold set, splits, run provenance, release gate |
| [Annotation Guideline](research/annotation-guideline.md) | How annotators label evidence, claims, results, conditions and questions |
| [Metric Definitions](research/metric-definitions.md) | Exact formulas and matching rules for every quality metric |
| [Security and Data Governance](security/security-and-data-governance.md) | Data classes, identity, tenant isolation, untrusted content, provider governance, testing plan |
| [ADR register](adr/README.md) | All architecture decision records, with their status |

## Implementation guides

| Document | Purpose |
|---|---|
| [Canonical Data Platform](architecture/data-platform.md) | How the ontology is stored and protected: where each invariant is enforced, tenant isolation, request handling, error codes, roles, changing the schema (M2) |
| [Ingestion and Extraction](architecture/ingestion.md) | How an uploaded PDF becomes verified canonical records: stages, parsing sandbox, extraction, verification layers, review decisions, retries, object storage, API (M3) |
| [Retrieval and Baseline Question Answering](architecture/retrieval.md) | How papers are chunked and indexed, how a question is planned, routed, searched and answered with checked citations, reported results with their conditions in answers, tenant isolation of the index, the retrieval comparison and what has and has not been measured (M4, M6) |
| [Scientific Knowledge Graph](architecture/knowledge-graph.md) | How relationships and citations are read from papers and kept as canonical records, how the graph is projected, rebuilt and checked, entity merges and review, bounded traversal, graph retrieval (configuration D) and what it was measured on (M5) |
| [GraphRAG and Corpus Intelligence](architecture/graphrag.md) | The community index derived from the knowledge graph: adapter, hierarchical communities, grounded reports, versioned builds and staleness, local and global search, the comparison with hybrid and graph retrieval and what it was measured on (M6) |
| [Research Intelligence](architecture/research-intelligence.md) | Conflict assessments with their rules, decisions and history, counter-evidence in answers and hypotheses, gap analysis, hypotheses with their requirements of review, template drafts and experiment proposals, the contradiction and hypothesis evaluations and what they were measured on (M7) |
| [Web Research Workspace](architecture/web-workspace.md) | The research screens: journeys and what each screen covers, routes and state, the PDF reader and its highlights, streamed answers, the results comparison, accessibility and tests (M8) |
| [Research Map](architecture/visualization.md) | The 3D and 2D research map: the scene read model, the galaxy, relations, timeline, semantic and evidence views and what their positions mean, how every link resolves to evidence, accessibility, rendering performance and how it was measured (M9) |
| [Desktop Application](architecture/desktop.md) | The connected desktop app: start-up and server check, the app commands and events the web app calls, webview security, desktop sign-in, releases and updates, limits (M10) |
| [Untrusted Content](security/untrusted-content.md) | What hostile files and model replies can try, what stops it, how it is tested and what remains (M11) |
| [Data Lifecycle](architecture/data-lifecycle.md) | Deleting projects, workspaces and tenants with a grace period, how a deletion runs and proves that nothing is left, exports, retention periods, adding a table (M11) |
| [Threat Model](security/threat-model.md) | Assets, trust boundaries, every threat with its control, the test that proves the control and what risk remains (M11) |
| [API Tokens](development/api-tokens.md) | How scripts and programs use the API: making a token, what it may do, rotation and revocation (M11) |
| [Local Development Setup](development/local-setup.md) | Prerequisites, first run, everyday commands, how the pieces connect, troubleshooting |
| [Backend README](../backend/README.md) | Backend layout, commands, configuration, sign-in, database roles |
| [Desktop README](../apps/desktop/README.md) | Desktop shell commands, security model, icons |

## Operations

| Document | Purpose |
|---|---|
| [Observability](operations/observability.md) | Metrics, traces and logs, what they may never contain, dashboards and alerts, running the monitoring stack |
| [Service Levels](operations/service-levels.md) | The targets, how each one is measured and what happens when it is missed |
| [Runbooks](operations/runbooks/README.md) | One page for each alert and for the incidents no alert can see |
| [Incident Response](operations/incident-response.md) | Who does what in a serious case |
| [Edge Security](operations/edge-security.md) | What a deployment puts in front of the API: reverse proxy, TLS, trusted proxies, and how the request limits are set and tuned |
| [Backup and Restore](operations/backup-and-restore.md) | Making encrypted backups, watching them, restoring step by step, the restore drill |
| [Failure Modes](operations/failure-modes.md) | What people see and what recovers by itself when a service, a provider or a worker fails |

## Conventions

- Each document starts with a header table: version, date, owner, status.
- Open questions are listed at the end of each document with a proposed default. Approving a document approves its defaults unless a question is answered otherwise.
- Changes to the ontology, the evidence policy or an accepted ADR go through a reviewed pull request.
