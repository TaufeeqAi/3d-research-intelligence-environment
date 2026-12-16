# Desktop permission register

Every native permission the webview holds, with its use (ADR-004, ADR-029, security requirement SEC-SC-5). The capability file `src-tauri/capabilities/default.json` must grant exactly these; `node scripts/check-desktop-permissions.mjs` fails CI otherwise.

Rules:

- A new permission needs a row here with its use case, reviewed in the pull request (architecture charter §7, rule 8).
- Native work is done by app commands declared in `src-tauri/build.rs`. Plugin JavaScript APIs are not granted: the dialog, notification, updater, single-instance, window-state and log plugins are driven from Rust inside those commands.
- The shell, fs, http, process and opener plugins must not be dependencies, registered or called. One exception is listed below: a plugin crate another plugin needs, which is compiled in but never registered and holds no permission.
- There is one capability, `default`, in `src-tauri/capabilities/default.json`. `tauri.conf.json` enables it by name; inline capabilities and capability files in other formats are refused. Capabilities must not allow remote URLs.

| Permission | Granted to | Use |
|---|---|---|
| `core:event:allow-listen` | main window | Receive the app's events: dropped files, menu actions, update notices, recovery notice |
| `core:event:allow-unlisten` | main window | Stop receiving an event when a page unmounts its listener |
| `allow-app-info` | main window | Show the app version and platform in About, and compare the version with the server's minimum |
| `allow-server-get` | main window | Read the stored server address at start |
| `allow-server-set` | main window | Save the server address typed on the Connect page (validated in Rust), then restart |
| `allow-server-clear` | main window | Forget the server and return to the Connect page |
| `allow-auth-sign-in` | main window | Start the sign-in in the system browser; Rust reads the provider from the stored server |
| `allow-auth-access-token` | main window | Get a short-lived access token for API calls; the refresh token never leaves Rust |
| `allow-auth-sign-out` | main window | Sign out: delete the stored refresh token and revoke it |
| `allow-import-pick-pdfs` | main window | Open the native file dialog for PDFs; returns one-time handles, never paths |
| `allow-import-read` | main window | Read a chosen file once, after its size and PDF signature are checked, to upload it |
| `allow-import-discard` | main window | Forget handles that will not be uploaded |
| `allow-notify` | main window | Tell the person that ingestion or a research run finished while the window was in the background |
| `allow-update-check` | main window | Look for a newer signed release (Help → Check for updates) |
| `allow-update-install` | main window | Download, verify and install the update, then restart |
| `allow-diagnostics` | main window | Put a redacted diagnostics report on the clipboard (Help → Copy diagnostics) |
| `allow-log-event` | main window | Write web app errors to the app's log, redacted and rate limited |

## Plugin crates pulled in by other plugins

Forbidden plugin crates that `Cargo.lock` may contain, and the only plugins allowed to pull them in. The check fails if another crate depends on them, if the app registers or calls them, or if a row here no longer matches `Cargo.lock`.

| Crate | Required by | Why it is allowed |
|---|---|---|
| `tauri-plugin-fs` | `tauri-plugin-dialog` | The dialog plugin returns the fs plugin's `FilePath` type and widens the fs scope when that plugin is registered. The app never registers it and grants none of its permissions, so the webview cannot read or write files; chosen paths stay in Rust |
