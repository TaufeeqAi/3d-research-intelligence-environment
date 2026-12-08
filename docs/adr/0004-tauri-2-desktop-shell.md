# ADR-004: Tauri 2 as the desktop shell

| Field | Value |
|---|---|
| ID | ADR-004 |
| Title | Tauri 2 as the desktop shell |
| Status | Proposed |
| Date | 2026-12-08 |
| Deciders | Principal architecture (pending approval) |
| Milestone | M10 Desktop (empty shell built in M1) |

## Context

Researchers want a desktop application for native document import, notifications and, later, local processing of private documents. The desktop client must reuse the shared React frontend (ADR-002) and must not duplicate research logic. Desktop software runs on machines we do not control and handles untrusted PDFs, so its native surface must be small and auditable.

## Problem

Which desktop framework should wrap the shared frontend, and what may the native layer do?

## Decision

- Use **Tauri 2** with a Rust core and the platform webview.
- **Rust owns:** application lifecycle, native file dialogs, constrained file operations, secure local configuration, notifications, update integration and (later) supervision of a local backend process (ADR-019).
- **React owns:** all research UI, visualization, evidence inspection and API interaction.
- **No research logic in Rust.** Extraction, verification, retrieval and scoring live only in the Python backend.
- Use Tauri's **capability and permission scopes** to grant the minimum: no unrestricted shell, filesystem or process APIs are exposed to the frontend. Each granted permission is listed with its use case in `apps/desktop` documentation.
- Installers and updates are **signed**; the updater only accepts signed artifacts.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Electron | Mature and widely used, but ships a full browser runtime (larger installers, more memory) and its Node integration needs careful hardening to reach the same least-privilege posture. Would win if a required capability cannot be provided safely in Tauri. |
| Web app only (installable PWA) | No controlled native file access or local process supervision for a future offline mode. Remains acceptable until a desktop need is validated. |
| Native per-platform apps | Triple the UI work; contradicts the shared frontend. |

## Consequences

**Positive**

- Small installers and a narrow, declarative native permission model.
- Same React code as the web app.

**Negative / costs**

- Rendering depends on each platform's webview, so cross-platform UI and WebGL testing is required.
- Rust skills are needed for the native layer, even though it is kept thin.

## Security implications

Capabilities are deny-by-default. File access is limited to user-selected files and an application data directory. No arbitrary command execution is exposed. Content Security Policy is set for the webview. The desktop app authenticates to the backend with the same OIDC flow as the web app and stores tokens in the platform's secure storage.

## Operational implications

Code-signing certificates and update-signing keys must be managed as secrets. Release builds run per platform in CI. Crash reporting is opt-in and redacted.

## Migration implications

The shell is introduced empty in M1 to prove the build; features arrive in M10. Replacing the shell later affects only `apps/desktop`.

## Validation criteria

- [ ] The capability file grants only the permissions listed in the desktop permission register; a CI check fails on unlisted permissions.
- [ ] A test confirms the frontend cannot call shell or arbitrary filesystem APIs.
- [ ] An unsigned or tampered update is rejected (update test).
- [ ] Core journeys pass in the desktop app on each supported OS (M10 exit check).

## Reconsider when

A required native capability cannot be expressed safely in Tauri's capability model, or webview differences block core features on a supported platform.

## Related documents

- ADR-002, ADR-019, ADR-020
- [Security and Data Governance](../security/security-and-data-governance.md)
