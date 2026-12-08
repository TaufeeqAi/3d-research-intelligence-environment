# Product Requirements Document

| Field | Value |
|---|---|
| Document | Product Requirements Document (PRD) |
| Product | 3D Research Intelligence Environment |
| Version | 0.1 (draft for approval) |
| Date | 2026-12-08 |
| Owner | Product, with principal architecture |
| Status | Proposed |
| Related | [Domain Specification](../research/domain-specification.md), [Scientific Ontology](../research/scientific-ontology.md), [Evidence and Citation Policy](../research/evidence-and-citation-policy.md), [Architecture Charter](../architecture/architecture-charter.md) |

---

## 1. Problem

Researchers in fast-moving fields spend weeks turning a pile of papers into a clear picture of what is known and what to test next. Along the way they:

- compare numbers that were measured under different conditions without noticing;
- miss prior work that already tested an idea, or that contradicts it;
- rely on AI summaries whose citations do not always support the sentence they are attached to.

The product is a research environment in which every extracted claim and number links to a verified source location with its conditions, cross-paper questions are answered with checkable citations, and the path from literature to a falsifiable hypothesis is explicit.

## 2. Product statement

> An evidence-grounded research environment that extracts scientific claims, experiments and results from papers, links each one to its exact source, compares results under their actual conditions, and helps researchers move from questions to falsifiable hypotheses, with optional 2D and 3D exploration of the resulting knowledge.

## 3. Users

| Persona | Description | Primary needs |
|---|---|---|
| **Researcher** (PhD student, postdoc, research engineer) | Reads many papers a month in one area; plans experiments | Trustworthy extraction, condition-aware comparison, cross-paper answers, hypothesis development |
| **Reviewer** (senior researcher, PI, domain expert) | Checks extractions, resolves disputes, reviews hypotheses | Fast review queues, clear evidence, recorded decisions |
| **Workspace owner / PI** | Owns a lab's library and projects | Sharing, roles, visibility into the team's work |
| **Organization admin** | Manages users and policy | Identity, roles, audit, data controls |
| **System operator** | Runs the platform | Health, failures, cost, recovery |

The first domain is predictive video world models ([Domain Specification](../research/domain-specification.md)).

## 4. User journeys and acceptance criteria

### Journey A: Build a research corpus

*A researcher creates a project, imports 20 papers on action-conditioned video prediction, watches ingestion progress and reviews what was extracted.*

| ID | Acceptance criterion |
|---|---|
| A1 | The researcher can create a workspace and a project, and add papers by PDF upload (other import routes are listed in §5). |
| A2 | Each import shows its ingestion state (Ontology §5.3) and, on failure, the failed stage and a retry action. |
| A3 | Importing the same file twice does not create a second paper version. |
| A4 | For each paper, the researcher sees extracted research questions, methods, datasets, metrics, results with conditions, limitations and claims, each with its review status. |
| A5 | Every accepted item opens the PDF at the highlighted source span in one action. |
| A6 | Unverified items appear only in a review tray, clearly labelled. |

### Journey B: Explore scientific knowledge

*The researcher looks at which methods use which datasets and follows citation paths between papers.*

| ID | Acceptance criterion |
|---|---|
| B1 | The researcher can browse papers, methods, datasets, metrics, researchers and their relationships in list and table views. |
| B2 | Every relationship shown can be opened to its supporting evidence or its inference basis. |
| B3 | Citation paths between two papers can be listed. |
| B4 | Graph views (2D, later 3D) are optional; every task in this journey can be completed in list and table views. |

### Journey C: Investigate a research question

*"Which methods report the best FVD on a given dataset at 64×64 with 2 context frames, and which of those numbers are comparable?"*

| ID | Acceptance criterion |
|---|---|
| C1 | The researcher asks a question in natural language and sees progress while the answer is built. |
| C2 | Every consequential assertion in the answer cites an evidence span (Evidence Policy §7, C1). |
| C3 | Numbers appear with their key conditions and comparability level. |
| C4 | The answer includes a counter-evidence and caveats section stating what was searched. |
| C5 | The answer and its evidence bundle can be saved and exported with citations intact. |

### Journey D: Investigate disagreement

*Two papers appear to disagree about whether a technique improves long-horizon prediction.*

| ID | Acceptance criterion |
|---|---|
| D1 | The researcher can select two claims or results and open a conflict assessment. |
| D2 | The assessment lists matching, differing and unknown conditions. |
| D3 | It shows supporting evidence for each side, alternative explanations and a proposed conflict type. |
| D4 | A reviewer records a decision, and the history of the assessment is kept. |

### Journey E: Develop a research hypothesis

*The researcher turns an observed gap into a hypothesis and an experiment proposal.*

| ID | Acceptance criterion |
|---|---|
| E1 | A hypothesis cannot be accepted without a prediction, at least one falsification criterion, a coverage record and a recorded counterevidence search (Ontology I8). |
| E2 | Candidate gaps state the searched scope; the product never presents "nothing found" as proof of a gap. |
| E3 | An experiment proposal lists datasets, baselines, metrics with protocols and planned conditions, and shows which reported baselines are comparable with the planned conditions. |
| E4 | AI-drafted hypotheses stay `proposed` until a person accepts them. |

## 5. Functional requirements

Priority: **M** = required for the MVP (§8), **L** = later.

### 5.1 Workspace and access

| ID | Requirement | Priority |
|---|---|---|
| FR-WS-1 | Create organizations, workspaces and projects | M |
| FR-WS-2 | Invite members with roles (owner, researcher, reviewer, viewer) | M |
| FR-WS-3 | Select library papers into projects | M |
| FR-WS-4 | Organization administration, audit log viewing | L |

### 5.2 Import and ingestion

| ID | Requirement | Priority |
|---|---|---|
| FR-IN-1 | PDF upload with size and page limits | M |
| FR-IN-2 | Import by arXiv ID or DOI | M |
| FR-IN-3 | BibTeX import; reference-manager import | L |
| FR-IN-4 | Supplementary file upload | L |
| FR-IN-5 | Ingestion status, per-stage retry, cancellation | M |
| FR-IN-6 | Paper version detection and version history | M (basic) |
| FR-IN-7 | Related-paper discovery from external scholarly APIs, within their terms | L |

### 5.3 Extraction and evidence

| ID | Requirement | Priority |
|---|---|---|
| FR-EX-1 | Extract research questions, methods, datasets, metrics, results with conditions, limitations and claims | M |
| FR-EX-2 | Verify each extracted item under Evidence Policy §5 | M |
| FR-EX-3 | Evidence inspector: PDF with highlighted span beside the item, its version and its verification record | M |
| FR-EX-4 | Review tray for unverified items; accept, correct or reject | M |
| FR-EX-5 | Entity resolution with alias management and reversible merges | M (basic) |
| FR-EX-6 | Dispute and correction workflow | L |

### 5.4 Retrieval and answers

| ID | Requirement | Priority |
|---|---|---|
| FR-RA-1 | Hybrid retrieval (dense + lexical + structured filters) | M |
| FR-RA-2 | Grounded answers with span-level citations and citation validation | M |
| FR-RA-3 | Counter-evidence and caveats section | M |
| FR-RA-4 | Streamed progress events | M |
| FR-RA-5 | Saved answers and reports with export (Markdown, LaTeX, PDF) | M (Markdown), L (others) |
| FR-RA-6 | Graph-assisted retrieval for relational questions | M (basic) |
| FR-RA-7 | GraphRAG for corpus-level questions, only if it passes its benchmark gate | L |

### 5.5 Comparison and analysis

| ID | Requirement | Priority |
|---|---|---|
| FR-CA-1 | Results table with condition columns and comparability levels (Domain Specification §6) | M |
| FR-CA-2 | Export results table to CSV and LaTeX | M |
| FR-CA-3 | Conflict assessment workflow | L |
| FR-CA-4 | Gap analysis with coverage records | L |
| FR-CA-5 | Hypothesis builder and experiment proposals | L |

### 5.6 Exploration and visualization

| ID | Requirement | Priority |
|---|---|---|
| FR-VZ-1 | List and table navigation of entities and relationships | M |
| FR-VZ-2 | 2D relationship graph | M (basic) |
| FR-VZ-3 | 3D views: research galaxy, relationship explorer, semantic map, timeline, evidence canvas | L |
| FR-VZ-4 | Accessible alternatives for every visual view | M for each view shipped |

### 5.7 Desktop

| ID | Requirement | Priority |
|---|---|---|
| FR-DT-1 | Desktop application connected to a hosted backend | L |
| FR-DT-2 | Local processing and offline use | L (only if required by customers) |

## 6. Non-functional requirements

| ID | Area | Requirement |
|---|---|---|
| NFR-1 | Provenance | 100% of accepted extracted items have resolvable evidence (Ontology I1) |
| NFR-2 | Isolation | Zero successful cross-tenant accesses in tests and in production |
| NFR-3 | Idempotency | Repeated imports and retries never duplicate canonical records |
| NFR-4 | Recoverability | Every supported interruption point of ingestion and research runs can resume |
| NFR-5 | Reproducibility | Every extraction, retrieval, research and evaluation run records model, prompt, schema, parser and configuration versions |
| NFR-6 | Security | Uploaded documents are untrusted input; parsing is sandboxed; agents get least-privilege tools |
| NFR-7 | Accessibility | Keyboard navigation, screen-reader access to evidence, reduced motion and high-contrast options |
| NFR-8 | Performance | Provisional targets in [Metric Definitions](../research/metric-definitions.md) and the architecture charter, recalibrated after measurement |
| NFR-9 | Observability | Every request and job is traceable across API, workers and workflow steps |
| NFR-10 | Data control | Project export and deletion; no training of models on customer data |

## 7. Success measures

These are initial targets to calibrate, not achieved results. Exact definitions are in [Metric Definitions](../research/metric-definitions.md).

| Dimension | Initial target |
|---|---:|
| Accepted claims with traceable evidence | 100% |
| Source locator resolution | ≥ 99% |
| Citation support precision (curated benchmark) | ≥ 95% |
| Retrieval recall@10 (curated benchmark) | ≥ 90% |
| Tenant isolation tests | 100% pass |
| Ingestion idempotency | No duplicate canonical records |
| Workflow recovery | All supported interruption points recover |
| Scientific quality regression | No unapproved critical regression |
| 3D usability | No material degradation of core tasks against an accessible baseline |

No optimization against these targets begins until their measurement definitions and annotation procedures are approved.

## 8. MVP boundary

**Included:** workspaces and projects; PDF and arXiv/DOI import; basic paper versioning; extraction with evidence verification; PostgreSQL canonical records; hybrid retrieval; grounded answers with citation validation; results table with comparability; basic relationship graph (list and 2D); benchmark and evaluation harness; basic React interface.

**Not included:** 3D research galaxy; global GraphRAG; full conflict-assessment workbench; hypothesis workbench; desktop distribution; full enterprise administration and dedicated tenants.

**MVP acceptance test:** import a group of papers, ask a cross-paper question, retrieve relevant passages, compare claims and produce a report in which every consequential factual assertion links to verifiable source evidence, checked by an independent reviewer.

## 9. Release stages

| Stage | Contents | Audience |
|---|---|---|
| Engineering alpha | Ingestion, evidence extraction, basic retrieval | Internal |
| Research alpha | Graph, evidence inspection, cross-paper questions | Internal + domain reviewers |
| Private beta | Web workspace, GraphRAG experiments, conflict analysis, hypothesis workbench | Invited research groups |
| Desktop beta | Desktop application and its security validation | Invited users |
| Enterprise release candidate | Tenant isolation, identity, audit, observability, recovery, capacity tests | Selected organizations |
| General availability | Support model, documentation, operational ownership, security review | Public |

## 10. Non-goals

- Automatically discovering every research gap in a domain.
- Processing 100 million papers at launch.
- Replacing expert peer review.
- Determining scientific truth.
- Treating model confidence as a calibrated probability of correctness.
- Rendering an entire corpus as individual 3D objects.
- Giving agents unrestricted access to tools or infrastructure.
- Introducing microservices or Kubernetes before workload evidence justifies them.

## 11. What the product may and may not claim

| May say | May not say |
|---|---|
| "Every accepted claim links to its verified source." | "Finds research gaps automatically." |
| "Compare results under their actual conditions." | "Tells you what is true." |
| "From papers to a falsifiable hypothesis." | "Autonomous AI scientist." |
| Measured benchmark numbers, with benchmark version and date | Any accuracy figure not measured on the benchmark |

## 12. Assumptions

1. Initial users are technical researchers who tolerate early software.
2. Most first-domain papers are open access, so the pilot corpus can be stored and processed.
3. Domain experts are available to annotate the benchmark and review extractions.
4. LLM providers with acceptable data terms (no training on customer data, limited retention) are available.

## 13. Open questions

| ID | Question | Owner |
|---|---|---|
| PQ-1 | Who are the first design-partner research groups? | Product |
| PQ-2 | Hosted service only, or also self-hosted for some organizations? | Product + architecture |
| PQ-3 | Which LLM providers are acceptable under their data terms? | Security + AI architecture |
| PQ-4 | Is the business model and pricing in scope for this charter, or a separate document? | Product |
| PQ-5 | Team size and availability, which sets realistic milestone durations | Product |
