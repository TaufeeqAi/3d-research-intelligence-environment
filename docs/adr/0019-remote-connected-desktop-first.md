# ADR-019: Remote-connected desktop first; local engine later

| Field | Value |
|---|---|
| ID | ADR-019 |
| Title | Remote-connected desktop first; local engine later |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M10 Desktop |

## Context

The desktop app (ADR-004) could either connect to a hosted or self-hosted backend, or bundle a local research engine (Python sidecar with local parsing, indexing and optionally local inference). A local engine supports offline use and local-only data handling, but adds packaging, process supervision, local database migrations, backups and a larger security surface.

## Problem

Which desktop execution mode ships first?

## Decision

- **Mode A (first release): connected desktop.** The Tauri shell runs the shared React app and talks to a hosted or self-hosted FastAPI backend over HTTPS using the same API and OIDC flow as the web app.
- **Mode B (later, by ADR): local research engine.** Rust supervises a bundled Python sidecar for local parsing, indexing and optional local inference. Requirements recorded now so Mode A does not block it:
  - authenticated localhost communication with a session-scoped secret; no open local port without authentication;
  - supervised lifecycle (start, health check, restart, shutdown) and signed binaries;
  - a single-user local store may use **SQLite** behind the same repository ports, keeping compatibility with hosted PostgreSQL;
  - local backup and export, migrations, crash recovery, offline behaviour and data-at-rest protection are planned before release.
- **No research logic in Rust** in either mode.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Local engine first | Large packaging and security effort before any validated offline need. |
| Bundle PostgreSQL locally | Heavy for a single-user app; SQLite behind the same ports is lighter. |
| No desktop app | Acceptable until native import, notifications or local processing are needed; the shell is cheap to keep. |

## Consequences

**Positive**

- Desktop reaches feature parity quickly by reusing the web app and backend.
- One backend to secure and evaluate.

**Negative / costs**

- No offline use in the first desktop release.
- Mode B will require domain logic to run against SQLite, so repository ports must avoid PostgreSQL-only behaviour in domain code.

## Security implications

Mode A has the same server-side controls as the web app. Mode B introduces local secrets, a local process and local data storage; its threat model must be reviewed before release (ADR-020 parsing rules still apply locally).

## Operational implications

Mode A: desktop releases are independent of backend deployments as long as the API version is supported; the app checks API compatibility on start. Mode B would add per-OS packaging of a Python runtime.

## Migration implications

Mode B is additive: a new ADR, a sidecar package and a SQLite adapter. Hosted users are unaffected.

## Validation criteria

- [ ] Core user journeys pass in the connected desktop app on each supported OS (M10 exit check).
- [ ] The app refuses to operate against an unsupported API version with a clear message.
- [ ] Repository port contract tests run against PostgreSQL now; a SQLite run is added when Mode B starts.

## Reconsider when

Offline use or local-only processing becomes a requirement from paying customers or from data-handling constraints.

## Related documents

- ADR-002, ADR-004, ADR-005, ADR-020
