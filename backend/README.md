# Backend

FastAPI application and (from milestone M3) worker processes. Python 3.14+, managed with [uv](https://docs.astral.sh/uv/).

## Layout

```text
app/
  main.py            composition root: builds the app and wires adapters to services
  api/               HTTP layer: routes, schemas, sign-in, error mapping (no business
                     logic)
  application/       use cases (identity, library, claims) and the ports they need
  domain/            pure Python scientific model: vocabularies, models, invariants,
                     text normalization, roles
  infrastructure/    adapters that implement ports: PostgreSQL today (table
                     definitions, tenant-scoped unit of work, repositories); vector
                     index, object storage and LLM providers later
  cli.py             operator commands: create tenants and users
  core/              configuration, structured logging, OpenTelemetry
  openapi_export.py  writes the OpenAPI document for the TypeScript client
migrations/          Alembic (expand-and-contract; see migrations/env.py)
tests/unit/          fast tests, no external services
tests/integration/   need PostgreSQL (skipped when RESEARCH_TEST_DATABASE_URL is unset)
```

The boundary rules of the [architecture charter §5](../docs/architecture/architecture-charter.md#5-boundary-rules) are enforced by import-linter (`[tool.importlinter]` in `pyproject.toml`): the domain imports no frameworks, application services import no web or database frameworks, and the API layer never imports infrastructure directly.

## Commands

Run from `backend/` (or use the `pnpm api:*` scripts from the repository root).

| Task | Command |
|---|---|
| Install dependencies | `uv sync` |
| Run the API with reload | `uv run uvicorn app.main:create_app --factory --reload --host 127.0.0.1 --port 8000 --no-proxy-headers --no-server-header` |
| Apply migrations | `uv run alembic upgrade head` |
| Create a tenant and its administrator | `uv run python -m app.cli create-tenant --help` |
| Add a user with a role | `uv run python -m app.cli add-user --help` |
| Create a migration | `uv run alembic revision --autogenerate -m "short description"` |
| Lint and format check | `uv run ruff check . && uv run ruff format --check .` |
| Type check | `uv run mypy` |
| Architecture boundaries | `uv run lint-imports` |
| Tests | `uv run pytest` (add `-m "not integration"` to skip database tests) |

API docs are served at <http://127.0.0.1:8000/api/docs> and the OpenAPI document at `/api/v1/openapi.json`.

## Configuration

Settings are read from environment variables prefixed `RESEARCH_` and from the repository-level `.env` file (see [`.env.example`](../.env.example)). OpenTelemetry uses the standard `OTEL_*` names. Outside `local`/`test`, the database URL must be set explicitly and localhost CORS origins are rejected.

Two database roles are used:

- **`research_owner`** owns the schema and runs migrations (`RESEARCH_MIGRATION_DATABASE_URL`).
- **`research_app`** is the runtime role (`RESEARCH_DATABASE_URL`): it can read and write rows but cannot change the schema or bypass row-level security. The integration tests check this.

## Sign-in

`RESEARCH_AUTH_MODE=dev` (the default) trusts the `X-Dev-Subject` header, which names a user created with the operator commands. It exists so the platform can be used before the OIDC integration is built. The application refuses to start in this mode in `staging` and `production`, and `oidc` is not implemented yet, so there is currently no way to run a shared deployment. That is intended.

## Data platform

How tenancy, invariants, transactions, errors and schema changes work is described in [Canonical Data Platform](../docs/architecture/data-platform.md). In short: every unit of work is one transaction bound to one tenant, row-level security confines it, and the database refuses states that break the scientific invariants.

## Database access

Access is synchronous (SQLAlchemy 2 + psycopg 3), and FastAPI runs synchronous handlers in its thread pool. This behaves the same on Linux and Windows. Revisit only if profiling shows the thread pool is a bottleneck.
