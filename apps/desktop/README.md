# Desktop app

A [Tauri 2](https://v2.tauri.app) application around the shared web app (`apps/web`). It is **connected** (ADR-019): it talks to a hosted or self-hosted API and contains no research logic (ADR-004). Rust does the native work only: the server setting, sign-in tokens, PDF import, notifications, updates and logs. The design is in [ADR-029](../../docs/adr/0029-desktop-connection-sign-in-and-updates.md) and the interface the web app calls is in [docs/architecture/desktop.md](../../docs/architecture/desktop.md).

## Commands

From the repository root (prerequisites: [local setup §1](../../docs/development/local-setup.md#1-prerequisites)):

| Task | Command |
|---|---|
| Development window (hot reload) | `pnpm desktop:dev` |
| Installer build | `pnpm desktop:build` |
| Permission check | `pnpm desktop:check-permissions` |
| Rust checks | `cd apps/desktop/src-tauri && cargo fmt --check && cargo clippy --all-targets -- -D warnings && cargo test` |
| End-to-end build (debug, web app embedded, `e2e` feature) | `pnpm --filter @research/desktop e2e:build` |
| End-to-end tests (Windows; on Linux wrap in `dbus-run-session -- xvfb-run -a`) | `pnpm desktop:e2e` |
| Start check (any OS, macOS in CI) | `pnpm --filter @research/desktop e2e:start-check` |

In development the window loads the Vite dev server (`http://localhost:5173`). On first start the app asks for the server address; for a local API enter `http://127.0.0.1:8000`. The address is stored in the app's configuration directory (`server.json`); the app restarts when it changes.

On Windows the Rust build needs the MSVC C++ build tools. Without them, run the Rust checks in a Linux container with the packages of the CI `desktop` job.

## Source

| File | Responsibility |
|---|---|
| `src-tauri/src/lib.rs` | Start-up: CSP for the stored server, plugins, state, menu, window events |
| `src-tauri/src/commands.rs` | The app commands the webview may call |
| `src-tauri/src/server.rs` | Address validation and the stored server |
| `src-tauri/src/csp.rs` | The Content Security Policy |
| `src-tauri/src/auth/` | OIDC sign-in in the system browser: discovery, PKCE, loopback redirect, refresh, revocation; the credential store |
| `src-tauri/src/import.rs` | One-time file handles for picked and dropped PDFs |
| `src-tauri/src/notify.rs`, `updates.rs`, `menu.rs` | Notifications, signed updates, the native menu |
| `src-tauri/src/diagnostics.rs` | Redacted logs, crash notes, the unclean-exit marker, the diagnostics report |

## Security model

- **Capabilities.** The main window may call only the app commands declared in `src-tauri/build.rs` and listen to events. Each grant has a row in [PERMISSIONS.md](PERMISSIONS.md); `pnpm desktop:check-permissions` (in CI) fails on any difference, on plugin permissions, on remote-URL capabilities, on capabilities other than `default.json` or inline in the configuration, and on the shell, fs, http, process or opener plugins in `Cargo.toml`, `Cargo.lock` (except the fs crate the dialog plugin needs, listed in the register) or the Rust sources.
- **Content Security Policy.** Built at start: scripts only from the app, network only to the app, Tauri's IPC and the one stored server.
- **Sign-in.** The system browser with a loopback redirect and PKCE. The refresh token is kept in the OS credential store (Windows Credential Manager, macOS Keychain, Secret Service) under the service `app.researchintelligence.desktop`, or in memory when no store is available. The webview receives only short-lived access tokens.
- **Files.** The webview gets one-time handles to files the person picked or dropped, never paths. Rust checks the size (256 MB at most) and the `%PDF-` signature before handing over the bytes; the server applies its own upload limit.
- **Logs.** `research-desktop.log` in the app's log directory, rotated at 5 MB, five files kept. Tokens, codes and authorization headers are redacted. Crash notes (`crash-*.log`) are written next to it. Nothing is sent anywhere.

Adding a permission requires a documented use case in the pull request (architecture charter §7, rule 8) and the narrowest command that serves it.

## Releases and updates

1. Raise the version in `src-tauri/tauri.conf.json`, `src-tauri/Cargo.toml` and `package.json`.
2. Push a tag `desktop-v<version>`. The `Release desktop app` workflow checks the tag and waits for a reviewer to approve the `desktop-release` environment. It then builds Windows (NSIS, MSI), macOS (universal DMG) and Linux (AppImage, deb) bundles, signs the update bundles and uploads them with `latest.json` to a draft release.
3. Check the draft and publish it. Installed apps find it through `releases/latest/download/latest.json`, verify its signature against the public key in `tauri.conf.json`, and offer to install it.

**Release environment.** Create the environment `desktop-release` once (Settings → Environments) with required reviewers and a deployment rule allowing tags `desktop-v*` only. Store every signing secret below as a secret of that environment, not of the repository, so no other workflow or branch can read them. The workflow builds the web assets before any secret is set, runs `tauri build` without its build hook, restores no caches and gives each secret only to the step that uses it.

**Updater key.** The public key is in `tauri.conf.json` (`plugins.updater.pubkey`). The private key and its password are kept outside the repository by the maintainer and must be stored as the environment secrets `TAURI_SIGNING_PRIVATE_KEY` and `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`. Keep an offline backup: without the key, installed apps cannot be updated, and a new key can only reach them through a release signed with the old one.

**Operating-system signing.** Not set up yet, so Windows SmartScreen and macOS Gatekeeper warn on first install (on macOS: right-click the app, choose Open). The workflow signs automatically once these environment secrets exist: `WINDOWS_CERTIFICATE` (base64 PFX) and `WINDOWS_CERTIFICATE_PASSWORD`; `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD` (app-specific) and `APPLE_TEAM_ID`.

**Linux.** The in-app updater works for the AppImage. Deb installs update through the package manager.

## Recovery

| Situation | What happens |
|---|---|
| The app crashed or was killed | On the next start the web app is told (`app://recovered`) and offers Help → Copy diagnostics |
| The server setting is damaged | It is ignored and the Connect page opens |
| The server is down | "Can't reach the server" with Retry and Change server; nothing is lost |
| The sign-in provider refuses the stored session | The app signs out and asks to sign in again |
| The provider is busy or down, or the credential store is locked | The session is kept; the web app shows the error and can try again |
| No credential store on Linux | Sign-in works; the session ends when the app closes |

## Tests

`cargo test` covers address validation, the CSP, the whole sign-in against a fake provider (stray callbacks ignored, refresh, rotation, revocation only at the issuing provider, cancel, a sign-out during the code exchange, a provider that is busy or refuses, a locked or missing credential store, expiry on both clocks, capped lifetimes), the credential store through keyring's mock store, file handles, redaction, crash detection, the capability and build manifest, and update signatures: a fixture signed with a throwaway test key (`tests/fixtures`, its secret key was discarded) verifies, and the same bundle with one byte flipped, or checked against the release key, is refused.

### End-to-end tests

`e2e/` drives the real app with [WebdriverIO](https://webdriver.io). On Linux, [tauri-driver](https://v2.tauri.app/develop/tests/webdriver/) launches it through WebKitWebDriver. On Windows the test launches it with WebView2's DevTools port open on `127.0.0.1:9222`, and msedgedriver (matching the installed WebView2 runtime, named by `MSEDGEDRIVER` or found on `PATH`) attaches to it: the port msedgedriver asks for when it launches an app itself is not honoured on GitHub's Windows runners. macOS has no WebDriver for its webview, so CI only starts the app there and checks its log.

- **The app under test** is a debug build with the web app embedded and the `e2e` Cargo feature, under which "Import PDFs" returns the file named in `RESEARCH_DESKTOP_E2E_PICK` instead of opening the native dialog, no update check runs, and WebView2 opens its DevTools port on the port named in `RESEARCH_DESKTOP_E2E_DEVTOOLS_PORT`. The feature refuses to compile in a release build, so none of this can ship.
- **The server** is `e2e/support/stub-api.mjs`, a plain Node server on `127.0.0.1` that serves the web app's own test fixtures. Every JSON answer is validated against `packages/contracts/openapi.json`, and each spec fails if an answer broke the contract or the app asked for something the stub does not serve, so the stub cannot drift from the API. Run it alone with `node apps/desktop/e2e/support/stub-api.mjs --port 8787`.
- **Each spec file** gets its own app session with clean settings (`e2e/wdio.conf.mjs`): on Linux under its own XDG folders, on Windows and macOS after the app's folders are wiped. Specs either start with `server.json` already pointing at the stub or, for the Connect page, with none.

| Spec | Checks |
|---|---|
| `connect` | Wrong addresses are refused with the right message; a server on this computer is stored as `http://127.0.0.1:<port>`; the app restarts, and when started again opens the server's sign-in page |
| `server-check` | A server with API version 2 is refused, Change server shows the current address; a server needing app 99.0.0 asks for an update and names this version; a failing server shows "Can't reach the server" and Retry recovers |
| `sign-in` | An unknown subject is told so; a registered one reaches the workspaces; every request carried the subject and came from the webview's own origin |
| `import` | Choose files uploads exactly the picked PDF's bytes (name, size, SHA-256, type) and the upload is followed to "Completed" |
| `ask-evidence` | A streamed answer cites its source; "Open in PDF" opens the reader at the cited span, shows the quoted passage and draws the PDF page |
| `map` | The map asks for the workspace's graph and draws it with WebGL, or shows its table where WebGL is missing |

Run output (app and driver logs per spec, on Windows also the app's console and msedgedriver's own log, and the generated PDF) is written to `e2e/.output/`, which CI keeps when a run fails.

## Icons

`app-icon.png` is the 1024 px source. Regenerate the platform icons with `pnpm --filter @research/desktop tauri icon app-icon.png`, then delete the generated `android/` and `ios/` folders (mobile targets are not built).
