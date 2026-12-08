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
| M6 GraphRAG | Next |

Extraction runs without a language model by default, using deterministic rules; its items wait for a person's review. With `RESEARCH_EXTRACTOR=anthropic` and an API key, Claude extracts and an independent Claude call checks that each piece of evidence supports its item, which lets the system accept items on its own. Search and answering also run without a model by default: the built-in embedding measures word overlap rather than meaning, and the built-in answer consists only of quotations from the papers; `RESEARCH_EMBEDDER=http` and `RESEARCH_SYNTHESIZER=anthropic` replace them. Retrieval quality on real papers has not been measured yet: the evaluation harness exists, the curated benchmark does not. Graph retrieval finds citing sentences that text search cannot on a synthetic fixture, but also costs rank on some lookup questions, so it is off by default (`use_graph`). There are no research screens in the web application yet; it still shows API health and a sample-data explorer.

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
pnpm api:dev                     # terminal 1: API on http://127.0.0.1:8000
pnpm api:worker                  # terminal 2: ingestion worker
pnpm dev                         # terminal 3: web app on http://localhost:5173
pnpm desktop:dev                 # optional: desktop window
```

## Checks

| Area | Command |
|---|---|
| Backend lint, types, architecture boundaries | `pnpm api:check` |
| Backend tests (integration tests need `pnpm services:up`) | `pnpm api:test` |
| Frontend lint, formatting, types, tests | `pnpm lint && pnpm format:check && pnpm typecheck && pnpm test` |
| API contract and generated client | `pnpm contracts:generate` (commit the result) |

CI runs all of these on every pull request, plus the desktop build, the API container build, a dependency audit and a secret scan ([.github/workflows/ci.yml](.github/workflows/ci.yml)).

## Documentation

| If you want to… | Read |
|---|---|
| Set up a development machine | [Local Development Setup](docs/development/local-setup.md) |
| Understand what the product does and for whom | [Product Requirements](docs/product/product-requirements.md) |
| Understand the architecture, principles and milestones | [Architecture Charter](docs/architecture/architecture-charter.md) |
| Use the API, or change the database schema | [Canonical Data Platform](docs/architecture/data-platform.md) |
| Understand how a paper is ingested and verified | [Ingestion and Extraction](docs/architecture/ingestion.md) |
| See the data model every subsystem depends on | [Scientific Ontology](docs/research/scientific-ontology.md) |
| Know when something counts as evidence | [Evidence and Citation Policy](docs/research/evidence-and-citation-policy.md) |
| Learn the first domain and its comparability rules | [Domain Specification](docs/research/domain-specification.md) |
| See how quality is measured | [Benchmark Specification](docs/research/benchmark-specification.md) |
| Review architectural decisions | [ADR register](docs/adr/README.md) |

The full document map is in [docs/README.md](docs/README.md).

## Technology

React 19, TypeScript and Vite for the web client; Three.js with React Three Fiber for 3D views; Tauri 2 for the desktop shell; Python, FastAPI, SQLAlchemy and Alembic for the backend; PostgreSQL as the canonical store; Qdrant for retrieval; Redis; S3-compatible object storage; OpenTelemetry for tracing. LangGraph arrives with the first AI workflows. Each choice is recorded in an ADR.

## Repository layout

```text
apps/web/            React application
apps/desktop/        Tauri desktop shell
packages/            shared TypeScript packages: ui, scene, state, api-client, contracts
backend/             FastAPI application, migrations, tests
infrastructure/      Docker Compose, PostgreSQL init scripts, OpenTelemetry collector config
evaluations/         benchmark schemas
docs/                charter, ADRs, development guides
scripts/             repository scripts
```
