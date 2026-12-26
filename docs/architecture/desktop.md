# Desktop application

The desktop app is the shared web app in a Tauri 2 shell, connected to a hosted or self-hosted API (ADR-004, ADR-019). Rust handles the native work: the server setting, sign-in tokens, file import, notifications, updates, logs. Research logic stays in the backend; the UI stays in React. Decisions are in [ADR-029](../adr/0029-desktop-connection-sign-in-and-updates.md).

## 1. Start-up

```text
app starts
 └─ Rust reads server.json ──none──► Connect page (type an address) ──► server_set ──► restart
        │ origin
        ▼
 CSP connect-src = 'self' ipc: http://ipc.localhost <origin>
        ▼
 web app: server_get → GET <origin>/api/v1/meta
        ├─ unreachable ───────────► "Can't reach the server" (Retry, Change server)
        ├─ api_version unsupported ► "This server needs a different version of the app"
        ├─ app older than min_desktop_version ► "Update the app" (update_check)
        └─ ok ► sign-in method from meta
               ├─ dev  ► development sign-in page (subject), as on the web
               └─ oidc ► auth_access_token → none? ► "Sign in" ► auth_sign_in (system browser)
```

The web app supports API major versions `["1"]`. The desktop app's version is compared with `min_desktop_version` as `major.minor.patch`.

## 2. App commands

Every command below is declared in `src-tauri/build.rs` and granted by name in `src-tauri/capabilities/default.json`. Names are snake_case; arguments and results are JSON with snake_case fields. Errors are rejected promises whose value is `{ code: string, message: string }`; `message` is a sentence for the person.

| Command | Arguments | Result | Notes |
|---|---|---|---|
| `app_info` | none | `{ version, platform, arch, server: string \| null, recovered: { crashed: boolean } \| null }` | `platform`: `windows`, `macos` or `linux`. `recovered` repeats `app://recovered` for a web app that starts listening late |
| `server_get` | none | `{ origin: string } \| null` | |
| `server_set` | `{ origin: string }` | never resolves (restarts) | Validates, normalizes (lowercase scheme and host, no trailing slash, default port dropped; an address typed without a scheme gets `https://`, or `http://` for this computer), stores, forgets the old server's session (at most 5 s waiting for its provider), restarts. Error codes: `invalid_address`, `insecure_address`, `storage_failed` |
| `server_clear` | none | never resolves (restarts) | Forgets the session, back to the Connect page. Code: `storage_failed` |
| `auth_sign_in` | `again: boolean` | `{ expires_at: string, persisted: boolean }` | Reads `<origin>/api/v1/meta`; for `oidc`, runs the loopback flow in the system browser. With `again` the provider has to ask who the person is (`prompt=login`), also when that browser is still signed in there: needed after the server ended the session (ADR-035). `persisted` is false when no credential store was available, so the session ends with the app. A second call, or `auth_sign_out`, cancels a sign-in that has not finished, even one already exchanging its code; that sign-in keeps nothing. Codes: `not_oidc`, `cancelled` (also when the person declines at the provider, or a sign-out or newer sign-in came first), `timed_out` (5 min), `provider_error`, `no_server`, `server_unreachable`, `sign_in_failed` (the browser or the loopback listener could not start) |
| `auth_access_token` | none | `string \| null` | Current access token, refreshed when it expires within 60 s; null when signed out or the provider refused the refresh token for good (`invalid_grant`, `invalid_client`, `unauthorized_client`). Errors keep the session, so the call can simply be tried again: `provider_unreachable` (network, a busy or failing provider: 408, 429, 5xx, or any other answer), `credential_store_unavailable` (the OS credential store is locked or refused access; unlock it, or sign out and in again) |
| `auth_sign_out` | none | `null` | Deletes the stored refresh token, and revokes it at the provider that issued it when that provider allows |
| `import_pick_pdfs` | none | `PickedFile[]` | Native multi-file dialog filtered to PDF; empty when cancelled |
| `import_read` | `{ token: string }` | raw bytes (`ArrayBuffer`) | One-time: the handle is gone after reading. Codes: `unknown_file`, `not_a_pdf`, `too_large`, `unreadable` |
| `import_discard` | `{ tokens: string[] }` | `null` | Forget handles that will not be read |
| `notify` | `{ title: string, body: string }` | `boolean` | Shown only while the window is not focused; true when shown. Plain text; title cut to 80, body to 240 characters |
| `update_check` | none | `UpdateInfo \| null` | Code `update_unavailable` when the manifest cannot be read |
| `update_install` | none | never resolves (restarts) | Download, verify signature, install, restart. Emits `update://progress`. Codes: `no_update`, `invalid_signature`, `update_failed`, `update_unavailable` |
| `diagnostics` | none | `string` | Redacted report: versions, OS, webview, server origin, recent log lines |
| `log_event` | `{ level: "error" \| "warn" \| "info", message: string }` | `null` | Frontend errors into the app log; redacted, cut to 2,000 characters, at most 30 a minute |

```ts
interface PickedFile { token: string; name: string; size: number }
interface UpdateInfo { version: string; notes: string | null; date: string | null }
```

## 3. Events (Rust → webview)

| Event | Payload | When |
|---|---|---|
| `import://hover` | `{ active: boolean }` | Files are dragged over the window (true) or the drag left or ended (false). The webview's own HTML drop events receive no files in the desktop app |
| `import://dropped` | `{ accepted: PickedFile[], rejected: { name: string, reason: "not_a_pdf" \| "too_large" \| "not_a_file" }[] }` | Files dropped on the window |
| `menu://action` | `"import" \| "switch_server" \| "sign_out" \| "check_updates" \| "copy_diagnostics" \| "about"` | A native menu item was chosen |
| `update://available` | `UpdateInfo` | Background check found an update (10 s after start, then every 6 h) |
| `update://progress` | `{ downloaded: number, total: number \| null }` | During `update_install` |
| `app://recovered` | `{ crashed: boolean }` | The previous run did not exit cleanly; `crashed` when it panicked. Sent once, 2 s after the first page load |

## 4. Webview security

- **CSP** (set at start by Rust): `default-src 'self'; script-src 'self'; worker-src 'self' blob:; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; font-src 'self' data:; connect-src 'self' ipc: http://ipc.localhost <server origin>; object-src 'none'; base-uri 'self'; frame-ancestors 'none'; form-action 'none'`.
- **Capability**: only the app commands above plus `core:event:allow-listen` and `core:event:allow-unlisten` (the webview listens to events; it never emits them). See the [permission register](../../apps/desktop/PERMISSIONS.md); `pnpm desktop:check-permissions` fails CI on any difference.
- **Navigation**: the window shows pages of the app only (and those of the development server under `tauri dev`). Any other address is stopped in `src-tauri/src/navigation.rs`, because the CSP does not limit where a page navigates and a script could otherwise carry a token out in an address. New windows are refused, which is Tauri's default.
- **No plugin JavaScript APIs** are granted. Forbidden plugins: shell, fs, http, process, opener with arbitrary targets. The fs crate is compiled in because the dialog plugin needs it, but it is never registered and holds no permission; the check allows it only through that plugin. Capabilities live only in `capabilities/default.json`; inline capabilities in the configuration are refused.
- **Files on disk**: `server.json` and `session.json` in the app's configuration directory (no secrets); `research-desktop.log` (rotated, redacted), `crash-*.log` and `running.marker` in its log directory.

## 5. Sign-in on the desktop

1. Rust fetches `<origin>/api/v1/meta`, then `<issuer>/.well-known/openid-configuration`.
2. It binds `127.0.0.1:0`, builds `redirect_uri = http://127.0.0.1:<port>/callback`, a random `state` and a PKCE S256 challenge, and opens the authorization URL in the system browser.
3. Only a request to `/callback` carrying the expected `state` ends the wait; the browser tab then gets a short "You can close this tab" page. Any other request (no `state` or another one, with a code or an error) gets an error page and the wait goes on, so another program on the computer can neither end the sign-in nor plant a code. Each connection is read on its own, so one that sends nothing holds nothing up.
4. Rust exchanges the code (client id, verifier, redirect URI) at the token endpoint, keeps the access token in memory and stores the refresh token in the OS credential store under service `app.researchintelligence.desktop`, account `<origin>|<issuer>|<client id>`.
5. `auth_access_token` refreshes with the stored token when needed; the provider may rotate it. Expiry is checked on both the wall clock and the monotonic clock, so a computer that slept past the expiry refreshes, and so does one whose clock was set back; the lifetime the provider states is held to 5 s – 24 h.
6. A non-secret record of the session (`session.json`: server, issuer, client id) lets the app find the stored refresh token after a restart; it is written only when the credential store holds the token. If the server now names another provider or client, or the provider refuses the refresh (`invalid_grant`, `invalid_client`, `unauthorized_client`), the stored token is deleted and the app is signed out. A provider that cannot answer properly now, or a credential store that is locked, deletes nothing.
7. Sign-out deletes the token here first, then revokes it. After a restart the provider is looked up again, and the token is sent only if the server still names the issuer and client that issued it.

The provider's desktop client is a public client with PKCE required, standard flow only, and redirect URIs `http://127.0.0.1/*` on any port.

## 6. Releases and updates

- Only a tag `desktop-v<version>` runs `.github/workflows/release-desktop.yml` (it fails if the tag and `tauri.conf.json` disagree): Windows, macOS (universal) and Linux bundles, update bundles signed with `TAURI_SIGNING_PRIVATE_KEY`, and `latest.json`, in a draft release.
- The build job runs in the GitHub environment `desktop-release`. Its secrets are environment secrets, not repository secrets, and the environment has required reviewers and a deployment tag rule `desktop-v*`, so the signing keys are released to a run only after approval. Each secret is set only in the env of the step that needs it.
- The web assets are built in a step without secrets; `tauri build` then runs with an empty `beforeBuildCommand`, so no pnpm script runs while the signing key is in its environment. The release build restores no caches, and the checkout does not keep the GitHub token.
- The updater reads `https://github.com/TaufeeqAi/3d-research-intelligence-environment/releases/latest/download/latest.json`.
- OS code signing turns on when these environment secrets exist: Windows `WINDOWS_CERTIFICATE`, `WINDOWS_CERTIFICATE_PASSWORD`; macOS `APPLE_CERTIFICATE`, `APPLE_CERTIFICATE_PASSWORD`, `APPLE_SIGNING_IDENTITY`, `APPLE_ID`, `APPLE_PASSWORD`, `APPLE_TEAM_ID`.

## 7. End-to-end tests

The real app is driven by WebdriverIO on Linux, through tauri-driver and WebKitWebDriver under Xvfb, and on Windows, where the test starts the app with WebView2's DevTools port open on the loopback interface and msedgedriver for the installed WebView2 attaches to it, against a stub API on `127.0.0.1` whose every JSON answer is validated against `packages/contracts/openapi.json`. The journeys: connect (and refuse bad addresses), refuse an unsupported API version and an outdated app, retry an unreachable server, sign in, import a PDF and follow ingestion, ask a question and open the cited passage in the reader, open the research map. macOS has no WebDriver for its webview, so CI builds and starts the app there and checks its log. The test hooks, the DevTools port among them, exist only under the `e2e` Cargo feature, which refuses to compile in a release build. Details and commands are in [apps/desktop/README.md](../../apps/desktop/README.md#end-to-end-tests).

## 8. Limits

| Limit | Consequence |
|---|---|
| No offline use | Without the server the app shows "Can't reach the server"; nothing is cached for offline reading (ADR-019 Mode B) |
| One server at a time | Switching servers restarts the app and needs a new sign-in |
| No OS code signing yet | First install shows SmartScreen or Gatekeeper warnings |
| Linux without a Secret Service | The session ends when the app closes |
