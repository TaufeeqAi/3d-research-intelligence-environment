# ADR-029: Desktop server connection, OIDC sign-in and signed updates

| Field | Value |
|---|---|
| ID | ADR-029 |
| Title | Desktop server connection, OIDC sign-in and signed updates |
| Status | Proposed |
| Date | 2026-12-15 |
| Deciders | Principal architecture (pending approval), product owner |
| Milestone | M10 Desktop application |

## Context

ADR-004 chose Tauri 2 for the desktop shell, and ADR-019 chose a connected desktop app first: the shell runs the shared React app against a hosted or self-hosted API. The shell built in M1 opens a window over the web build and nothing else. Its API address is fixed at build time, it has no native features, and the API accepts only the development sign-in (`X-Dev-Subject`), which is refused outside local, test and CI environments. Security requirements SEC-ID-1 (OIDC with PKCE for browser and desktop clients), SEC-SC-4 (signed desktop releases, verified updates) and SEC-SC-5 (minimum native permissions, each with a documented use) apply. The M10 exit gate is feature parity for core tasks, secure permissions, and reliable installation and updates.

## Problem

How does a desktop app that ships without a fixed server find its server, sign in to it, reach only it, import local files, and update itself, without widening the native surface beyond what each feature needs?

## Decision

**Server connection**

- The person types the server address on first start. Rust validates and stores it in the app's configuration directory: an `https` origin, or `http` only for a loopback host (`127.0.0.1`, `localhost`, `[::1]`). No path, query or credentials.
- The API publishes `GET /api/v1/meta` (public, no secrets): server version, API major version, the oldest supported desktop version, and the sign-in method (`dev`, or `oidc` with issuer, public client ids, scopes and an optional audience parameter).
- The app must refuse a server whose API major version it does not support, or whose minimum desktop version is newer than the app, with a message that says which and offers an update check.
- The webview's Content Security Policy is built at start from the stored server: `connect-src` names exactly that origin (plus Tauri's IPC). Switching servers restarts the app. No other origin is reachable from the webview.

**Sign-in**

- `RESEARCH_AUTH_MODE=oidc` makes the API accept only bearer access tokens. The API must verify the signature against the issuer's published keys, and check issuer, audience, expiry and not-before with a configured clock skew. It must accept only asymmetric algorithms. It then resolves the issuer and subject to a registered user, exactly as the development sign-in resolves its subject. An unknown or inactive identity gets 401. Users are registered by an administrator (`create-tenant`, `add-user` with `--issuer`); there is no self-registration.
- The web app uses the authorization code flow with PKCE through a maintained OIDC client library, with tokens in session storage.
- The desktop app signs in through the **system browser** with a **loopback redirect** (RFC 8252): Rust listens on `127.0.0.1` on a random port for one callback, checks `state`, exchanges the code with the PKCE verifier, and keeps the tokens. Rust reads the sign-in method from the stored server's `/api/v1/meta` itself, so the webview cannot point sign-in at another provider.
- The refresh token is stored only in the OS credential store (Windows Credential Manager, macOS Keychain, Secret Service on Linux), keyed by server and issuer. Where no credential store is available, the session lasts until the app closes. The access token is held in Rust memory and handed to the webview on request, refreshed shortly before it expires. The refresh token never reaches the webview.
- Sign-out deletes the stored refresh token and revokes it when the provider offers a revocation endpoint.
- Idle and absolute session limits (SEC-ID-5) are set in the provider (refresh token idle and maximum lifetimes).
- The development sign-in stays for local work and tests, unchanged.

**Native surface**

- Every native call from the webview is an app command declared in the build manifest and granted by name in the window's capability. Plugin JavaScript APIs are not granted: plugins (dialog, notification, updater, single instance, window state, logging) are driven from Rust inside those commands. The shell, filesystem, HTTP and process plugins must not be installed.
- Each granted permission is listed with its use in the desktop permission register (`apps/desktop/PERMISSIONS.md`). CI fails when a capability grants a permission the register does not list, or when a forbidden plugin appears in the dependencies.
- File import: Rust opens the native file dialog (PDF filter) or receives files dropped on the window, and gives the webview one-time handles with name and size, never paths. The webview reads a handle once; Rust checks the size limit and the PDF signature first. The upload then goes through the same API call as the web app.
- Notifications are shown by an app command only while the window is not focused (ingestion job or research run finished or failed), as plain text.

**Updates and releases**

- The Tauri updater checks the update manifest on the public repository's latest GitHub release. Every update bundle is signed with the project's updater key; the public key is built into the app, and an unsigned or tampered bundle is rejected. The private key is held only as a CI secret and in the maintainer's offline backup.
- A tag-triggered workflow builds Windows (MSI and NSIS), macOS (universal DMG) and Linux (AppImage and deb) installers and publishes them with the signed update manifest as a draft release.
- Operating-system code signing (Authenticode, Apple Developer ID and notarization) is wired to CI secrets and switches on when the certificates exist. Until then the installers are unsigned at the OS level, and the install guide says what the warnings look like.

**Reliability**

- Rust writes a rotating log in the app's log directory and a crash note on panic. Logs are redacted (no tokens, no document text). Nothing is sent anywhere; "Copy diagnostics" puts a redacted report on the clipboard for the person to share.
- After an unclean exit the app says so on the next start. The app reopens the page last shown for the same server.

## Alternatives considered

| Alternative | Why not now |
|---|---|
| Custom URL scheme redirect for desktop sign-in | Any app can claim the same scheme on some platforms; RFC 8252 prefers loopback. Wins if a provider refuses loopback redirects. |
| Sign-in inside the webview | The webview could read the password and the provider's cookies, and many providers block embedded sign-in. |
| Refresh token in the webview (local storage or IndexedDB) | Any script injection would steal a long-lived credential. |
| CSP allowing every `https:` origin | Simpler, but a script injection could send data anywhere. Restarting on a server change is cheap. |
| Proxy all API calls through Rust | Moves API code into Rust and duplicates the client; the CSP gives the same containment. |
| Grant plugin JavaScript APIs (dialog, fs) | The webview could read any file the person can; one-time handles limit it to chosen files. |
| Private update host (bucket or separate repository) | The repository is public, so its releases are reachable without a token. A bucket wins if releases need access control. |

## Consequences

**Positive**

- One API contract and one sign-in model for web and desktop; the desktop app needs only an address.
- The native surface is a short list of named commands with documented uses.
- Updates are verified end to end, independently of OS code signing.

**Negative / costs**

- Rust now holds OAuth code (discovery, PKCE, refresh, revocation), which needs its own tests.
- Linux sessions without a Secret Service end when the app closes.
- Until OS code signing is bought, Windows SmartScreen and macOS Gatekeeper warn on first install.
- Administrators must register users by issuer and subject before they can sign in.

## Security implications

Token verification follows SEC-ID-1: asymmetric algorithms only, issuer and audience pinned, short clock skew, keys refreshed on rotation with a rate limit. Tenant identity still comes only from the resolved principal (SEC-TI-1). The webview reaches one origin and holds only short-lived access tokens. File access is limited to files the person chose. Update integrity rests on the updater key; its loss means a new key must be shipped in a release signed with the old one. The desktop threat model is reviewed in M11.

## Operational implications

Deployments in `oidc` mode configure the issuer, audience and public client ids, and must list the desktop origins (`tauri://localhost`, `http://tauri.localhost`) in `RESEARCH_CORS_ORIGINS`. The provider's desktop client must allow `http://127.0.0.1` redirects on any port. A Keycloak realm for local work is included in the Compose stack. The updater private key and its password are CI secrets; certificate secrets are added when bought.

## Migration implications

`dev` remains the default mode, so existing local setups are unchanged. Moving a deployment to `oidc` means registering each user's identity with the provider's issuer. The desktop app built before this change has no server setting and must be reinstalled once; later versions update themselves.

## Validation criteria

- [ ] API tests: valid token accepted; expired, not-yet-valid, wrong issuer, wrong audience, unsigned, symmetric-algorithm, unknown-key and unregistered-identity tokens refused with 401 (`backend/tests/unit/test_oidc_tokens.py`).
- [ ] `/api/v1/meta` describes the sign-in method without secrets (`backend/tests/unit/test_server_meta.py`).
- [ ] Rust tests: server address validation; the loopback sign-in against a fake provider, including a wrong `state`; refresh and sign-out; file handles are one-time and refuse non-PDF and oversized files; a tampered update signature is rejected.
- [ ] CI: the permission register matches the capabilities, and forbidden plugins are absent.
- [ ] Desktop end-to-end tests on Windows and Linux: connect, refuse an unsupported server, sign in, import a PDF, follow ingestion, ask a question, open the evidence, open the research map.
- [ ] macOS: the app builds, bundles and starts in CI.

## Reconsider when

A provider used by a customer cannot register loopback redirects, offline use becomes a requirement (ADR-019 Mode B), or releases need access control.

## Related documents

- ADR-004, ADR-019, ADR-020, ADR-027
- [Desktop application](../architecture/desktop.md)
- [Security and Data Governance](../security/security-and-data-governance.md)
