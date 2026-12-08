# ADR-002: Shared React and TypeScript monorepo for web and desktop

| Field | Value |
|---|---|
| ID | ADR-002 |
| Title | Shared React and TypeScript monorepo for web and desktop |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M1 Engineering foundation |

## Context

There are two clients: a web application and a Tauri desktop application (ADR-004). Both show the same research workflows: paper library, evidence inspector, research questions, comparison matrix, hypotheses and visualizations. The backend is Python (FastAPI) and publishes an OpenAPI schema. The application is authenticated and highly interactive; search-engine indexing of app pages is not a goal.

## Problem

How should frontend code be organized so that both clients share features without drifting apart, and so that client types stay in sync with the API?

## Decision

- One repository with a **pnpm workspace** for TypeScript and a **uv** project for Python.
- `apps/web` (React 19 + TypeScript + Vite single-page application) and `apps/desktop` (Tauri shell loading the same frontend build).
- Shared packages: `ui`, `scene`, `research-explorer`, `evidence-viewer`, `comparison-engine`, `timeline`, `api-client`, `contracts`, `state`, `telemetry`.
- `packages/contracts` holds TypeScript types **generated from the versioned OpenAPI schema**. CI fails when generated types are stale. Hand-written duplicates of API types are not allowed.
- Server state uses TanStack Query; local interaction state uses Zustand; shareable exploration context lives in the URL.
- Platform-specific code (native dialogs, file access) sits behind a small adapter interface in `apps/desktop`; feature packages never import Tauri APIs directly.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Next.js (as in the v2 master plan) | Server rendering adds little to an authenticated, interactive app, and the desktop shell needs a static client build anyway. Would win if public, indexable pages become part of the app itself rather than a separate marketing site. |
| Separate repositories per client | Duplicate components and API types drift; cross-cutting changes need coordinated releases. |
| Adding Nx or Turborepo now | Useful for task caching at larger scale; pnpm workspaces are enough until CI time is measured as a problem. |

## Consequences

**Positive**

- One implementation of each research screen for both clients.
- API contract breaks are caught at build time.

**Negative / costs**

- Desktop-only needs must be expressed through adapters, which adds a small layer of indirection.
- A single lockfile means dependency upgrades affect both clients at once.

## Security implications

The generated client never accepts a workspace or tenant identifier as proof of access; it only sends identifiers, and the backend authorizes them (ADR-017). Dependency scanning covers the single lockfile. Tauri APIs are reachable only from the desktop adapter, which keeps the desktop capability surface small (ADR-004).

## Operational implications

One CI pipeline builds web, desktop and backend. Frontend telemetry (errors, performance) flows through `packages/telemetry` to OpenTelemetry (ADR-015).

## Migration implications

None at this stage; this ADR establishes the initial layout. Moving to a different bundler or framework later would be confined to `apps/*` if feature packages stay framework-light.

## Validation criteria

- [ ] A fresh clone installs and builds web and desktop with documented commands (M1 exit check).
- [ ] CI fails when the OpenAPI schema changes and `packages/contracts` is not regenerated (contract test).
- [ ] A lint rule fails when a package outside `apps/desktop` imports `@tauri-apps/*`.

## Reconsider when

Web and desktop diverge in most screens, or public, indexable application pages become a requirement.

## Related documents

- ADR-003, ADR-004, ADR-019
- [Architecture Charter](../architecture/architecture-charter.md)
