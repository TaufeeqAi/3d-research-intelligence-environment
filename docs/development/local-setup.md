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

### Load real papers (optional)

A new workspace is empty. To start with real papers, load the seed corpus of 28 open-access arXiv
papers on world models, model-based reinforcement learning and video prediction
([evaluations/corpora](../../evaluations/corpora/world-models.json)):

```bash
pnpm api:cli seed-corpus --corpus ../evaluations/corpora/world-models.json --subject alice \
    --workspace-name "World models" --project-name "World models"
```

The command checks every entry against the arXiv catalogue (add `--dry-run` to do only that),
downloads the PDFs at most one request every three seconds, and uploads them as `alice` into the
workspace and project, creating them when they do not exist. Each paper takes the title arXiv
records and the year its first version appeared. Running it again stores nothing new; it only gives
a year to a paper that has none.
The papers are only queued: the worker (`pnpm api:worker`, below) parses, extracts and indexes
them, which takes a few minutes per paper. With the default rule-based extractor they yield few
claims and results; choose a model for extraction in **Settings → AI models** (below), or set
`RESEARCH_EXTRACTOR=anthropic` and `ANTHROPIC_API_KEY` in `.env`, before starting the worker for
a full extraction, which is billed to that key per paper.

### Models and provider keys

An organization administrator stores provider keys and chooses the model of each task in
**Settings → AI models** (ADR-027). Keys are stored encrypted under a master key that never goes
into the database, so generate one first and put it in `.env`, then restart the API and the
worker:

```bash
pnpm api:cli generate-credentials-key   # prints {"credentials_key": "..."}
# .env: RESEARCH_CREDENTIALS_KEY=<that value>
```

On the page, **Add key** checks the key with the provider and stores it only if the provider
accepts it; afterwards only its last four characters are shown. Anthropic, OpenAI, Google Gemini,
Groq, OpenRouter, Together AI, Mistral, DeepSeek, Cerebras and Hugging Face take a key; Groq,
OpenRouter (models ending in `:free`), Gemini, Cerebras and Mistral have free tiers, and Ollama runs
open models on this machine with no key (`ollama serve`, endpoint `http://127.0.0.1:11434/v1`).
Then choose, for each task, the built-in rules or a model: for the whole organization, or for one
workspace. The support check must use a different model from extraction and answer drafting.
Free tiers often limit tokens per minute below what a whole paper needs, so extraction with them
can fail as `provider_error` (413 or 429); answer drafting and the support check fit them better.

Papers already ingested with the rule-based extractor can be extracted again with a model: choose
it for extraction (or set the two values in `.env`), restart the worker, and queue every paper of
the workspace again (the summary of `seed-corpus` prints the workspace id):

```bash
pnpm api:cli reingest --subject alice --workspace-id <workspace id>
```

Stages whose inputs did not change (parsing, for example) reuse their earlier output, so only
extraction and what follows it runs again. A paper still being ingested is skipped and reported.

### Sign in through an identity provider (optional)

The development sign-in above trusts a header. To try the real sign-in (ADR-029) locally, start
the Keycloak of the compose `identity` profile. Its development realm (`infrastructure/keycloak/
research-realm.json`) has the web client `research-web`, the desktop client `research-desktop`,
a script client `research-dev-cli` and one user, `researcher` with the password
`researcher-dev`, whose subject is always `6f1c7d1e-3c55-4a8e-9d0b-2f4b1c9e0a11`. All of it is
for this machine only.

```bash
docker compose -f infrastructure/compose.yaml --profile identity up -d --wait identity
                              # Keycloak on http://127.0.0.1:8080 (admin console: admin / admin_dev)
pnpm api:cli create-tenant --name "Keycloak Lab" --slug keycloak-lab \
    --admin-subject 6f1c7d1e-3c55-4a8e-9d0b-2f4b1c9e0a11 --admin-name "Dev Researcher" \
    --issuer http://127.0.0.1:8080/realms/research
```

Then switch the API to `oidc` in `.env` (the commented `RESEARCH_OIDC_*` lines of `.env.example`
match this realm) and restart it. In this mode the API accepts only bearer access tokens and
ignores `X-Dev-Subject`. Scripts use an [API token](api-tokens.md), which works in both modes. To
try the check of the provider's own tokens from the command line:

```bash
TOKEN=$(curl -s -d grant_type=password -d client_id=research-dev-cli \
  -d username=researcher -d password=researcher-dev -d scope=openid \
  http://127.0.0.1:8080/realms/research/protocol/openid-connect/token | jq -r .access_token)
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:8000/api/v1/me
```

Users are registered by issuer and subject, never by email: `add-user --issuer <issuer>
--subject <sub>` for each person, where `<sub>` is the `sub` claim of their tokens (Keycloak
shows it as the user's ID). The realm issues 5-minute access tokens, ends a browser session after
30 minutes idle or 10 hours, and allows `offline_access` so the desktop app can stay signed in.
The desktop client accepts the redirect `http://127.0.0.1/callback` on any port: Keycloak ignores
the port of a loopback redirect (RFC 8252), while another path, `localhost` or any other host is
refused, and PKCE (S256) is required.

Then, in three terminals:

```bash
pnpm api:dev                  # API on http://127.0.0.1:8000  (docs: /api/docs)
pnpm api:worker               # ingestion worker: parses, extracts, verifies and indexes uploads
pnpm dev                      # web app on http://localhost:5173
```

Open <http://localhost:5173> and sign in with the subject you created (`alice`). Create a
workspace, upload PDFs in its library and follow them on the Ingestion page; when a paper is
`Completed`, create a project, add the paper and ask a question or compare results
([Web Research Workspace](../architecture/web-workspace.md)).

The same steps work against the API directly. To ingest a paper, upload it (the response
contains the ingestion job; follow it with `GET /api/v1/workspaces/{w}/ingestion-jobs/{id}`):

```bash
curl -H "X-Dev-Subject: alice" -F "file=@paper.pdf"      http://127.0.0.1:8000/api/v1/workspaces/<workspace id>/uploads
```

Uploaded files and pipeline artifacts are kept under `backend/.data/objects` by default
(`RESEARCH_STORAGE_BACKEND=filesystem`). To use the S3-compatible store from compose instead,
set `RESEARCH_STORAGE_BACKEND=s3` and the `RESEARCH_S3_*` values from `.env.example`; the bucket
is created on first use.

Extraction uses deterministic rules unless `RESEARCH_EXTRACTOR=anthropic` and
`ANTHROPIC_API_KEY` are set, and counter-evidence uses the built-in cue judge unless
`RESEARCH_COUNTEREVIDENCE=anthropic`. Without a key nothing is sent to any provider.

When the job is `COMPLETED` the paper is in the search index. To ask about it, put it
in a project and ask (`<w>`, `<p>` and `<paper>` are the workspace, project and paper ids):

```bash
API=http://127.0.0.1:8000/api/v1/workspaces/<w>
curl -H "X-Dev-Subject: alice" -H "Content-Type: application/json" \
     -d '{"name": "World models"}' $API/projects
curl -H "X-Dev-Subject: alice" -X PUT $API/projects/<p>/papers/<paper>
curl -H "X-Dev-Subject: alice" -H "Content-Type: application/json" \
     -d '{"question": "What are the limitations of the method?"}' \
     $API/projects/<p>/research-runs
```

`POST $API/projects/<p>/search` returns the ranked passages without an answer, and
`GET $API/search-index` says whether the index is complete. By default the embedding
and the answer need no model (see
[Retrieval and Baseline Question Answering](../architecture/retrieval.md) §4.2 and §6
for what that means for quality); `RESEARCH_EMBEDDER=http` and
`RESEARCH_SYNTHESIZER=anthropic` change that.

Answers about reported results carry the results with their conditions by default
(`RESEARCH_ROUTED_PATHS=structured`). The themes of the corpus need a build of the
community index (`pnpm api:cli build-graphrag-index …`, or "Rebuild the themes" in the
web app); community search runs only when a request asks for it, or when
`RESEARCH_ROUTED_PATHS` includes `graphrag_local` and `graphrag_global` (see
[GraphRAG and Corpus Intelligence](../architecture/graphrag.md)).

Open <http://localhost:5173/system> (no sign-in needed). The **System status** panel should show the API as reachable and the database as available.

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
| Load the open-access papers of a seed corpus into a workspace | `pnpm api:cli seed-corpus --corpus ../evaluations/corpora/world-models.json --subject … --workspace-name … [--project-name …] [--dry-run] [--limit N]` |
| Run the ingestion worker (until stopped / until the queue is empty) | `pnpm api:worker` / `pnpm api:worker -- --drain` |
| Bring the search index in line with the stored papers of a workspace | `pnpm api:cli reindex --tenant-id … --workspace-id …` (add `--rebuild` to write every point again) |
| Compare retrieval configurations on gold questions | `pnpm api:cli evaluate-retrieval --tenant-id … --workspace-id … --project-id … --questions <folder>` (A to D by default; `--configurations C,D,E,R` adds GraphRAG and routing, after a theme index build) |
| Score conflict detection and assessment on gold contradiction pairs | `pnpm api:cli evaluate-conflicts --tenant-id … --workspace-id … --project-id … --pairs <folder>` (no search index needed) |
| Check the structure and coverage disclosure of a project's hypotheses and gap analyses | `pnpm api:cli evaluate-hypotheses --tenant-id … --workspace-id … --project-id …` |
| Queue every paper of a workspace for ingestion again (after changing the extractor) | `pnpm api:cli reingest --subject … --workspace-id …` (add `--limit N` for the N most recent papers) |
| Build a workspace's knowledge graph again from its canonical records | `pnpm api:cli rebuild-graph --tenant-id … --workspace-id …` (add `--derive` for papers ingested before the graph existed) |
| Check the knowledge graph against its records | `pnpm api:cli check-graph --tenant-id … --workspace-id …` |
| Build the theme index (GraphRAG communities) of a workspace at once | `pnpm api:cli build-graphrag-index --tenant-id … --workspace-id …` (add `--force` to build when nothing changed); the web app's Themes page asks the worker for the same |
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
- **Request limits.** The API counts requests per person, tenant and address ([Edge security](../operations/edge-security.md)). Locally it counts inside its own process; set `RESEARCH_RATE_LIMIT_STORE=redis` and `RESEARCH_REDIS_URL` in `.env` to use the Redis from Compose. It answers only to local names: to open it from another computer, add its name or address to `RESEARCH_ALLOWED_HOSTS`. The tests of the shared counts run when `RESEARCH_TEST_REDIS_URL` is set, for example to `redis://127.0.0.1:6379/9`.
- **The built web app** with its web server and security policy: `docker compose -f infrastructure/compose.yaml --profile app up -d --build`, then <http://127.0.0.1:8088>.
- **Tracing.** Set `OTEL_EXPORTER_OTLP_ENDPOINT=http://127.0.0.1:4318` in `.env`, restart the API, then watch spans arrive with `docker compose -f infrastructure/compose.yaml logs -f otel-collector`. Every log line carries `request_id`, and `trace_id` when a span is active. For dashboards, alerts and a view of traces and logs, start the monitoring stack with `pnpm monitoring:up` ([Observability](../operations/observability.md)).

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
| `/api/v1/health/ready` reports `search_index` as failing, or search answers `503` | Qdrant is not running or not reachable at `RESEARCH_QDRANT_URL`. Start it with `pnpm services:up`. Tests do not need it: they keep the index in memory. |
| A paper is ingested but search finds nothing in it | The paper is not selected into the project being searched, or the worker was not running when it was ingested. Check `GET /workspaces/{w}/search-index`; `pnpm api:cli reindex` fills what is missing. |
| The Themes page says there is no index, or that it is out of date | No build has run, or the graph changed after the last one. Request a build from the page (needs the permission to manage the workspace) with the worker running, or run `pnpm api:cli build-graphrag-index`. A stale build is still used until it is replaced. |
| A paper is ingested but has no relationships or citations in the graph | It was ingested before the graph existed, or the worker was stopped before it delivered the event. `GET /workspaces/{w}/graph` shows the current build; `pnpm api:cli rebuild-graph --derive` derives what is missing and rebuilds. |
| The first search after creating a collection is slow | Qdrant builds the collection and its payload indexes on first use; on a slow disk this can take a minute. Raise `RESEARCH_QDRANT_TIMEOUT_SECONDS` if it times out. |
| Every request answers `401` after switching to `oidc` | The token's issuer and subject are not registered (`create-tenant` or `add-user` with `--issuer`), the token's audience is not `RESEARCH_OIDC_AUDIENCE`, or it expired. The API log names the reason (`auth.token_refused`), never the token. |
| Requests answer `503` in `oidc` mode | The API could not load the provider's signing keys: the provider is down or `RESEARCH_OIDC_ISSUER` differs from the issuer the provider reports. |
| Integration tests are skipped | `RESEARCH_TEST_DATABASE_URL` / `RESEARCH_TEST_APP_DATABASE_URL` are not set. Copy `.env.example` to `.env`. |
| The `research_app` role or `research_test` database is missing | The init script runs only when the volume is first created. Reset with `docker compose -f infrastructure/compose.yaml down -v` (this deletes local data), then `pnpm services:up`. |
| The first command after installing dependencies is slow on Windows | Antivirus scanning of newly installed files. Later runs are fast. |
| Desktop build fails on Windows with linker or resource errors | Install the C++ Build Tools and switch Rust to MSVC: `rustup default stable-msvc`. |
| `pnpm install` reports a package as too new | pnpm holds back very recent releases as a supply-chain protection. Use the previous version rather than adding an exception. |
