# 3D Research Intelligence Environment

An evidence-grounded research environment for scientific literature. It extracts claims, experiments and results from papers, links every accepted item to its exact source location, compares results under their actual experimental conditions, answers cross-paper questions with checkable citations, and helps researchers move from questions to falsifiable hypotheses. Optional 2D and 3D views help navigate the resulting knowledge.

The first research domain is **predictive video world models**.

## Current status

| Milestone | Status |
|---|---|
| **M0** Charter and research requirements | Documents drafted, awaiting approval ([sign-off checklist](docs/architecture/architecture-charter.md#10-charter-sign-off-m0-exit-gate)) |
| **M1** Engineering foundation | Monorepo, backend, web app, desktop shell, local services, CI |
| **M2** Canonical data platform | Schema for the whole ontology, tenant isolation, database-enforced invariants, and an API to register papers, versions, evidence and claims and to review them ([how it works](docs/architecture/data-platform.md)) |
| **M3** Ingestion and extraction | Upload a PDF; a worker parses it in a sandbox, extracts claims, questions, experiments and results, verifies every quotation and number against the paper, and stores what passes with its exact location ([how it works](docs/architecture/ingestion.md)) |
| **M4** Retrieval and baseline RAG | Ingested papers are cut into passages and indexed for keyword, dense and hybrid search; a question about a project's papers is answered in statements that each cite an exact, re-checkable place in a paper, and what cannot be established is kept out of the answer ([how it works](docs/architecture/retrieval.md)) |
| **M5** Scientific knowledge graph | Relationships and citations are read from each ingested paper with their evidence, kept as canonical records and projected into a graph that can be rebuilt and checked; people merge entities and review relationships; the graph can be traversed within bounds and can add citation and entity evidence to search ([how it works](docs/architecture/knowledge-graph.md)) |
| **M6** GraphRAG and corpus intelligence | Communities of papers and entities are found in the knowledge graph and described by reports whose every finding rests on evidence, in versioned builds that record their models and prompts and know when the graph has moved on; local and global community search lead to passages that are cited like any other; rules route each question to the paths it needs, so answers about reported results show each number with its conditions and comparability, and community search is never used for a question about one paper. The benefit is shown on a synthetic fixture only, so community search is off by default ([how it works](docs/architecture/graphrag.md)) |
| **M7** Advanced research intelligence | Two claims or results can be put side by side in a conflict assessment: the conditions that match, differ or are unknown, the evidence of each side, alternative explanations and a proposed type, decided by a reviewer with every revision kept. Rules propose candidate conflicts and candidate gaps, and every gap analysis states what was searched. Every answer and every hypothesis is searched for counter-evidence, reported as found or as none found in the searched scope. A hypothesis goes to review only with a null hypothesis, a prediction, a falsification criterion, a record of what was searched and a counter-evidence search; drafts from gaps and conflicts wait for a person to accept them. Contradiction and hypothesis metrics are computed by code, on synthetic fixtures only so far ([how it works](docs/architecture/research-intelligence.md)) |
| **M8** Web research workspace | Research screens in the web and desktop app: workspaces, projects, the paper library with uploads and ingestion history, each paper's claims, results, questions and relationships with unverified items kept apart, a PDF reader that opens at the highlighted evidence, review queues, entities, relationship exploration, questions answered with streamed progress and exportable citations, and a results comparison with comparability reasons. M7 adds screens for conflict assessments, gap analyses and the hypothesis workbench. The screens share one design system (Tailwind CSS and Radix primitives, light and dark themes): a sidebar with the workspace switcher and projects, breadcrumbs, a command palette (Ctrl+K), and an overview page with the workspace's counts and the work waiting for review ([how it works](docs/architecture/web-workspace.md)) |
| **M9** 3D visualization | The research map: the knowledge graph as a space to move through, by theme, around one node, over time, by text similarity (always captioned with what its positions reflect) or as the passages behind a node's links. Every line opens to its statements and quoted evidence, with "Open in PDF" at the span; a 2D projection and a sortable table show the same records, and filters, selection and view live in the URL. One instanced engine with layouts in a worker draws 5,000 nodes at 40–60 FPS on an integrated GPU in a constant number of draw calls ([how it works](docs/architecture/visualization.md)) |
| **M10** Desktop application | The desktop app for Windows, macOS and Linux connects to a hosted or self-hosted server: the person types its address once, and the app checks the server's version and refuses one it cannot work with. Sign-in goes through the organization's identity provider (OIDC with PKCE) in the system browser; the long-lived token stays in the operating system's credential store, and the web app now offers the same sign-in. PDFs are imported from a native file dialog or by dropping them on the window, notifications say when ingestion or a question finishes, and updates are signed and verified before they install. The window can reach only the chosen server, every native permission is listed with its use and checked in CI, and end-to-end tests drive the app on Windows and Linux. Installers are not yet code-signed by the operating systems' publishers, so the first install shows a warning ([how it works](docs/architecture/desktop.md), [ADR-029](docs/adr/0029-desktop-connection-sign-in-and-updates.md)) |
| **M11** Security and reliability hardening | A [threat model](docs/security/threat-model.md) names every boundary, its controls and the test that proves each one; tests attack every route, table and identifier from another tenant. Uploaded PDFs are read in a process that the kernel closes in, and hidden or hostile text cannot steer a model or be cited. Requests are limited by cost before their body is read; programs use their own scoped, expiring [API tokens](docs/development/api-tokens.md), and every session of a person can be ended at once. Workspaces and projects can be exported, and deleted with proof that nothing is left ([how it works](docs/architecture/data-lifecycle.md)). Encrypted backups are restored in a [drill](docs/operations/backup-and-restore.md) that loses everything first, and each service is stopped in tests to show [what recovers by itself](docs/operations/failure-modes.md). Dashboards, alerts and a runbook for each of them are part of the repository ([observability](docs/operations/observability.md)); dependencies, images and the history are scanned in CI |

Extraction runs without a language model by default, using deterministic rules; its items wait for a person's review. An organization administrator can store provider keys in **Settings → AI models** and choose the model of each task (extraction, the support check, answer drafting, counter-evidence and theme reports) for the organization or one workspace: Anthropic, OpenAI, Google Gemini, Groq, OpenRouter, Together AI, Mistral, DeepSeek, Cerebras, Hugging Face, Ollama or any OpenAI-compatible endpoint, including free open models. Keys are checked with the provider, stored encrypted under a master key kept outside the database, and never shown again ([ADR-027](docs/adr/0027-provider-keys-and-a-model-per-task.md)). The deployment's own setting still applies where nobody chose: with `RESEARCH_EXTRACTOR=anthropic` and an API key, Claude extracts. With a model for extraction and a different one for the support check, an independent call checks that each piece of evidence supports its item, which lets the system accept items on its own. Search and answering also run without a model by default: the built-in embedding measures word overlap rather than meaning, and the built-in answer consists only of quotations from the papers; `RESEARCH_EMBEDDER=http` and `RESEARCH_SYNTHESIZER=anthropic` replace them. Retrieval quality on real papers has not been measured yet: the evaluation harness exists, the curated benchmark does not. Graph retrieval finds citing sentences that text search cannot on a synthetic fixture, but also costs rank on some lookup questions, so it is off by default (`use_graph`). The same holds for community search: on a synthetic fixture it finds evidence for corpus-level and neighbourhood questions that hybrid and graph retrieval miss, and routing keeps it away from simple questions, but its benefit on real papers is unmeasured, so the router adds only reported results unless `RESEARCH_ROUTED_PATHS` says otherwise. Conflict detection, gap analysis and hypothesis drafting are rules and templates, not a model: they propose, and a person decides. With the rule-based extractor most result conflicts are proposed as insufficient evidence, because the values are unreviewed and the datasets inferred; the built-in counter-evidence judge finds only sentences with a contrast cue, and `RESEARCH_COUNTEREVIDENCE=anthropic` asks Claude instead. The web application covers building a library, exploring relationships, asking questions, assessing disagreements and working on hypotheses without the 3D view.

## Quick start

Prerequisites: Node.js 24+, pnpm 11 (`corepack enable`), [uv](https://docs.astral.sh/uv/), Docker with Compose v2. Rust and the Tauri platform libraries are needed only for the desktop shell. Full details: [docs/development/local-setup.md](docs/development/local-setup.md).

```bash
cp .env.example .env
pnpm install
pnpm services:up                 # PostgreSQL, Redis, Qdrant, object storage, OTel collector
cd backend && uv sync && cd ..
pnpm api:migrate
pnpm api:cli create-tenant --name "Example Lab" --slug example-lab \
    --admin-subject alice --admin-name "Alice Example"   # your first user
pnpm api:cli seed-corpus --corpus ../evaluations/corpora/world-models.json --subject alice \
    --workspace-name "World models" --project-name "World models"   # optional: 28 arXiv papers
pnpm api:dev                     # terminal 1: API on http://127.0.0.1:8000
pnpm api:worker                  # terminal 2: ingestion worker
pnpm dev                         # terminal 3: web app on http://localhost:5173
pnpm desktop:dev                 # optional: desktop window
pnpm monitoring:up               # optional: Grafana on http://127.0.0.1:3000 with dashboards and alerts
```

To run the API, the worker and the built web app in containers instead, as a deployment would, use `docker compose -f infrastructure/compose.yaml --profile app up -d --build` after the migration, and open <http://127.0.0.1:8088>.

## Checks

| Area | Command |
|---|---|
| Backend lint, types, architecture boundaries | `pnpm api:check` |
| Backend tests (integration tests need `pnpm services:up`) | `pnpm api:test` |
| Restore drill: loses everything in containers of its own and restores it (needs Docker) | `python infrastructure/backup/drill.py` |
| Frontend lint, formatting, types, tests | `pnpm lint && pnpm format:check && pnpm typecheck && pnpm test` |
| API contract and generated client | `pnpm contracts:generate` (commit the result) |
| Desktop permissions against the register | `pnpm desktop:check-permissions` |
| Desktop end-to-end tests (Linux or Windows; see [apps/desktop](apps/desktop/README.md)) | `pnpm --filter @research/desktop e2e:build && pnpm desktop:e2e` |

CI runs all of these on every pull request, plus the desktop build and tests on Windows, macOS and Linux, the desktop end-to-end tests, the builds of the API and web images with a scan of their contents, audits of the dependencies and a secret scan ([.github/workflows/ci.yml](.github/workflows/ci.yml)). The restore drill and the tests that stop each service run every week and when the code they cover changes ([restore-drill.yml](.github/workflows/restore-drill.yml)).

## Documentation

| If you want to… | Read |
|---|---|
| Set up a development machine | [Local Development Setup](docs/development/local-setup.md) |
| Understand what the product does and for whom | [Product Requirements](docs/product/product-requirements.md) |
| Understand the architecture, principles and milestones | [Architecture Charter](docs/architecture/architecture-charter.md) |
| Use the API, or change the database schema | [Canonical Data Platform](docs/architecture/data-platform.md) |
| Let a script or a program use the API | [API Tokens](docs/development/api-tokens.md) |
| Understand how a paper is ingested and verified | [Ingestion and Extraction](docs/architecture/ingestion.md) |
| Find your way around the research screens | [Web Research Workspace](docs/architecture/web-workspace.md) |
| Read the research map and its views | [Research Map](docs/architecture/visualization.md) |
| See the data model every subsystem depends on | [Scientific Ontology](docs/research/scientific-ontology.md) |
| Know when something counts as evidence | [Evidence and Citation Policy](docs/research/evidence-and-citation-policy.md) |
| Learn the first domain and its comparability rules | [Domain Specification](docs/research/domain-specification.md) |
| See how quality is measured | [Benchmark Specification](docs/research/benchmark-specification.md) |
| Run the system: monitoring, backups, failures, incidents | [Observability](docs/operations/observability.md), [Backup and Restore](docs/operations/backup-and-restore.md), [Edge Security](docs/operations/edge-security.md), [Runbooks](docs/operations/runbooks/README.md) |
| Delete, export or keep data for a period | [Data Lifecycle](docs/architecture/data-lifecycle.md) |
| See the threats and what answers them | [Threat Model](docs/security/threat-model.md) |
| Review architectural decisions | [ADR register](docs/adr/README.md) |

The full document map is in [docs/README.md](docs/README.md).

## Technology

React 19, TypeScript and Vite for the web client; Three.js with React Three Fiber for 3D views; Tauri 2 for the desktop app; Python, FastAPI, SQLAlchemy and Alembic for the backend; PostgreSQL as the canonical store; Qdrant for retrieval; Redis; S3-compatible object storage; OpenTelemetry for tracing. LangGraph arrives with the first AI workflows. Each choice is recorded in an ADR.

## Repository layout

```text
apps/web/            React application
apps/desktop/        Tauri desktop app
packages/            shared TypeScript packages: ui, scene, state, api-client, contracts
backend/             FastAPI application, migrations, tests
infrastructure/      Docker Compose, PostgreSQL init scripts, OpenTelemetry collector config
evaluations/         benchmark schemas
docs/                charter, ADRs, development guides
scripts/             repository scripts
```
