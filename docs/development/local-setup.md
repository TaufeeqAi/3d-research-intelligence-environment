# Local Development Setup

| Field | Value |
|---|---|
| Document | Local Development Setup |
| Date | 2026-12-08 |
| Owner | Platform engineering |
| Related | [Architecture Charter](../architecture/architecture-charter.md), [backend/README.md](../../backend/README.md), [apps/desktop/README.md](../../apps/desktop/README.md) |

This guide takes a new developer from a clean machine to a running API, web app and desktop shell. It is the M1 exit gate: if any step here fails on a supported platform, that is a bug.

## 1. Prerequisites

| Tool | Version | Needed for | Install |
|---|---|---|---|
| Git | any recent | everything | <https://git-scm.com> |
| Node.js | 24 or newer (see `.node-version`) | web app, tooling | <https://nodejs.org> |
| pnpm | 11 (pinned in `package.json`) | JavaScript workspace | `corepack enable` (ships with Node) |
| uv | 0.8 or newer | Python backend | <https://docs.astral.sh/uv/> |
| Python | 3.13+ (3.14 is pinned in `backend/.python-version`) | backend | uv installs it automatically if missing |
| Docker with Compose v2 | recent | PostgreSQL, Redis, Qdrant, object storage, collector | Docker Desktop or Docker Engine |
| Rust (stable) | 1.85+ | desktop shell only | <https://rustup.rs> |

The desktop shell also needs the platform libraries Tauri depends on:

- **Windows:** Microsoft C++ Build Tools with the "Desktop development with C++" workload, and the MSVC Rust toolchain (`rustup default stable-msvc`). WebView2 is preinstalled on Windows 10 and 11.
- **macOS:** Xcode Command Line Tools (`xcode-select --install`).
- **Linux (Debian/Ubuntu):** `sudo apt install libwebkit2gtk-4.1-dev libayatana-appindicator3-dev librsvg2-dev libxdo-dev libssl-dev build-essential`.

See <https://v2.tauri.app/start/prerequisites/> for other distributions.

## 2. First run

From the repository root:

```bash
cp .env.example .env          # local development settings; never commit .env
pnpm install                  # JavaScript workspace
pnpm services:up              # PostgreSQL, Redis, Qdrant, object storage, OTel collector
cd backend && uv sync && cd ..  # Python environment
pnpm api:migrate              # apply database migrations
pnpm api:cli create-tenant --name "Example Lab" --slug example-lab \
    --admin-subject alice --admin-name "Alice Example"
                              # first tenant and user; sign requests with
                              # the header  X-Dev-Subject: alice
```

Then, in two terminals:

```bash
pnpm api:dev                  # API on http://127.0.0.1:8000  (docs: /api/docs)
pnpm dev                      # web app on http://localhost:5173
```

Open <http://localhost:5173>. The **System status** panel should show the API as reachable and the database as available.

For the desktop shell (with the API still running):

```bash
pnpm desktop:dev              # starts the web dev server and opens the desktop window
```

The first desktop build compiles the Rust dependencies and takes several minutes. Later builds are incremental.

## 3. Everyday commands

| Task | Command |
|---|---|
| Start / stop local services | `pnpm services:up` / `pnpm services:down` |
| Run the API | `pnpm api:dev` |
| Run the web app | `pnpm dev` |
| Run the desktop shell | `pnpm desktop:dev` |
| Backend lint, types, boundaries | `pnpm api:check` |
| Backend tests (unit + integration) | `pnpm api:test` |
| Frontend lint / format / types / tests | `pnpm lint`, `pnpm format:check`, `pnpm typecheck`, `pnpm test` |
| Web production build | `pnpm build` |
| Desktop installer build | `pnpm desktop:build` |
| Regenerate API contract and typed client | `pnpm contracts:generate` |

## 4. How the pieces connect

```text
Browser (localhost:5173) ── /api/* ──► Vite dev proxy ──► API (127.0.0.1:8000) ──► PostgreSQL (127.0.0.1:5432)
Desktop window ─────────── dev: same as browser; production build: http://127.0.0.1:8000 directly
API ── OTLP/HTTP ──► OpenTelemetry collector (127.0.0.1:4318)   [only when OTEL_EXPORTER_OTLP_ENDPOINT is set]
```

- **API contract.** FastAPI produces the OpenAPI document; `pnpm contracts:generate` writes it to `packages/contracts/openapi.json` and generates `packages/api-client/src/generated/schema.ts`. Commit both. CI fails if they are out of date.
- **Database roles.** The API connects as `research_app` (no schema changes, no row-level-security bypass). Migrations run as `research_owner`. The roles and the `research_test` database are created by `infrastructure/docker/postgres/sql/roles-and-databases.sql` the first time the PostgreSQL volume is created.
- **Tracing.** Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` in `.env`, restart the API, then watch spans arrive with `docker compose -f infrastructure/compose.yaml logs -f otel-collector`. Every log line carries `request_id`, and `trace_id` when a span is active.

## 5. Monorepo layout

```text
apps/
  web/              React + Vite application
  desktop/          Tauri shell around apps/web
packages/
  ui/               shared components and design tokens
  scene/            Three.js / React Three Fiber scene (receives DTOs, emits events)
  state/            local UI interaction state (Zustand)
  api-client/       typed HTTP client generated from contracts
  contracts/        OpenAPI document generated from the backend
backend/            FastAPI app, migrations, tests (uv project)
infrastructure/     Docker Compose, PostgreSQL init, OpenTelemetry collector config
scripts/            repository scripts (contract generation)
evaluations/        benchmark schemas and, later, datasets
docs/               charter, ADRs, development guides
```

Internal TypeScript packages are consumed as source (`exports` point at `src/index.ts`); there is no separate build step for them.

## 6. Troubleshooting

| Symptom | Cause and fix |
|---|---|
| Database connections stall for several seconds | Use `127.0.0.1`, not `localhost`, in database URLs. Services publish on IPv4 loopback only, and some systems resolve `localhost` to IPv6 first. `.env.example` already does this. |
| `pnpm services:up` fails with "port is already allocated" | Another service uses 5432, 6379, 6333, 9000 or 4318. Stop it, or change the host port in `infrastructure/compose.yaml` and the matching URL in `.env`. |
| Integration tests are skipped | `RESEARCH_TEST_DATABASE_URL` / `RESEARCH_TEST_APP_DATABASE_URL` are not set. Copy `.env.example` to `.env`. |
| The `research_app` role or `research_test` database is missing | The init script runs only when the volume is first created. Reset with `docker compose -f infrastructure/compose.yaml down -v` (this deletes local data), then `pnpm services:up`. |
| The first command after installing dependencies is slow on Windows | Antivirus scanning of newly installed files. Later runs are fast. |
| Desktop build fails on Windows with linker or resource errors | Install the C++ Build Tools and switch Rust to MSVC: `rustup default stable-msvc`. |
| `pnpm install` reports a package as too new | pnpm holds back very recent releases as a supply-chain protection. Use the previous version rather than adding an exception. |
