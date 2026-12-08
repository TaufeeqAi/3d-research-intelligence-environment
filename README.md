# 3D Research Intelligence Environment

An evidence-grounded research environment for scientific literature. It extracts claims, experiments and results from papers, links every accepted item to its exact source location, compares results under their actual experimental conditions, answers cross-paper questions with checkable citations, and helps researchers move from questions to falsifiable hypotheses. Optional 2D and 3D views help navigate the resulting knowledge.

The first research domain is **predictive video world models**.

## Current status

| Milestone | Status |
|---|---|
| **M0** Charter and research requirements | Documents drafted, awaiting approval ([sign-off checklist](docs/architecture/architecture-charter.md#10-charter-sign-off-m0-exit-gate)) |
| **M1** Engineering foundation | Monorepo, backend, web app, desktop shell, local services, CI |
| **M2** Canonical data platform | Schema for the whole ontology, tenant isolation, database-enforced invariants, and an API to register papers, versions, evidence and claims and to review them ([how it works](docs/architecture/data-platform.md)) |
| M3 Ingestion and extraction | Next |

Nothing uses a language model yet, by design: a paper can be registered, versioned and given evidenced, reviewed claims by hand through the API, and the rules that extraction will have to obey are already enforced. There is no file upload or parsing, and no research screens in the web application, which still shows API health and a sample-data explorer.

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
pnpm dev                         # terminal 2: web app on http://localhost:5173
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
