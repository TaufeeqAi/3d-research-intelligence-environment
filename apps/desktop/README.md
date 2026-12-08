# Desktop shell

A [Tauri 2](https://v2.tauri.app) application that wraps the shared web app (`apps/web`). In this first release it is **remote-connected** (ADR-019): it talks to a hosted or local API over HTTP and contains no research logic of its own (ADR-004).

## Commands

From the repository root (prerequisites: [local setup §1](../../docs/development/local-setup.md#1-prerequisites)):

| Task | Command |
|---|---|
| Development window (hot reload) | `pnpm desktop:dev` |
| Installer build | `pnpm desktop:build` |
| Rust checks | `cd apps/desktop/src-tauri && cargo fmt --check && cargo clippy -- -D warnings` |

In development the window loads the Vite dev server (`http://localhost:5173`) and API calls go through its proxy. The production build embeds `apps/web/dist` built with `--mode desktop`, which points the client at `http://127.0.0.1:8000` (see `apps/web/.env.desktop`). A user-configurable API address is part of milestone M10.

## Security model

- **Capabilities** (`src-tauri/capabilities/default.json`) grant the main window only `core:app:default` and `core:event:default`. The web app calls no native APIs yet. No filesystem, shell, process or HTTP plugins are installed.
- **Adding a permission** requires a documented use case in the pull request (architecture charter §7, rule 8) and the narrowest scope that serves it.
- **Content Security Policy** (`src-tauri/tauri.conf.json`) allows scripts only from the app itself and network connections only to the app, Tauri's IPC channel and the configured API origin.

## Icons

`app-icon.png` is the 1024 px source. Regenerate the platform icons with `pnpm --filter @research/desktop tauri icon app-icon.png`, then delete the generated `android/` and `ios/` folders (mobile targets are not built).
