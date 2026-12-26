//! The app commands the webview may call (docs/architecture/desktop.md §2). Each one is
//! declared in build.rs and granted by name in capabilities/default.json; nothing else native
//! is reachable from the webview.

use std::time::Duration;

use serde::{Deserialize, Serialize};
use tauri::ipc::Response;
use tauri::{AppHandle, Manager, State};
use tauri_plugin_dialog::DialogExt;
use tauri_plugin_notification::NotificationExt;
use tokio::sync::oneshot;

use crate::AppState;
use crate::auth::SignedIn;
use crate::diagnostics::{self, Recovered, ReportFacts};
use crate::error::{CommandError, CommandResult};
use crate::import::PickedFile;
use crate::notify::{MAX_BODY_CHARS, MAX_TITLE_CHARS, plain_text};
use crate::server::{self, ServerConfig, normalize_origin};
use crate::updates::UpdateInfo;
use crate::{MAIN_WINDOW, paths};

/// How long a server change waits for the old provider to confirm a sign-out.
const SIGN_OUT_GRACE: Duration = Duration::from_secs(5);

#[derive(Debug, Clone, Serialize)]
pub struct AppInfo {
    pub version: String,
    pub platform: &'static str,
    pub arch: &'static str,
    pub server: Option<String>,
    /// Set when the previous run did not exit cleanly (also sent as `app://recovered`).
    pub recovered: Option<Recovered>,
}

pub fn platform() -> &'static str {
    match std::env::consts::OS {
        "windows" => "windows",
        "macos" => "macos",
        _ => "linux",
    }
}

#[tauri::command]
pub fn app_info(app: AppHandle, state: State<'_, AppState>) -> AppInfo {
    AppInfo {
        version: app.package_info().version.to_string(),
        platform: platform(),
        arch: std::env::consts::ARCH,
        server: state.server.clone(),
        recovered: state.recovered,
    }
}

#[tauri::command]
pub fn server_get(state: State<'_, AppState>) -> Option<ServerConfig> {
    state.server.clone().map(|origin| ServerConfig { origin })
}

fn restart(app: &AppHandle) -> ! {
    use tauri_plugin_window_state::{AppHandleExt, StateFlags};
    if let Err(error) = app.save_window_state(StateFlags::all()) {
        log::warn!("the window position could not be saved: {error}");
    }
    diagnostics::end_run(&paths::log_dir(app));
    app.restart()
}

async fn forget_session(state: &AppState) {
    if tokio::time::timeout(SIGN_OUT_GRACE, state.auth.sign_out())
        .await
        .is_err()
    {
        log::warn!("the previous server's sign-out was not confirmed in time");
    }
}

fn storage_failed(error: std::io::Error) -> CommandError {
    log::error!("the server setting could not be saved: {error}");
    CommandError::new(
        "storage_failed",
        "The server address could not be saved on this computer.",
    )
}

#[tauri::command]
pub async fn server_set(
    app: AppHandle,
    state: State<'_, AppState>,
    origin: String,
) -> CommandResult<()> {
    let origin = normalize_origin(&origin)?;
    if state.server.as_deref() != Some(origin.as_str()) {
        forget_session(&state).await;
    }
    server::save(&state.config_dir, &ServerConfig { origin }).map_err(storage_failed)?;
    log::info!("the server address changed; restarting");
    restart(&app)
}

#[tauri::command]
pub async fn server_clear(app: AppHandle, state: State<'_, AppState>) -> CommandResult<()> {
    forget_session(&state).await;
    server::clear(&state.config_dir).map_err(storage_failed)?;
    log::info!("the server address was cleared; restarting");
    restart(&app)
}

#[tauri::command]
pub async fn auth_sign_in(state: State<'_, AppState>, again: bool) -> CommandResult<SignedIn> {
    state.auth.sign_in(again).await
}

#[tauri::command]
pub async fn auth_access_token(state: State<'_, AppState>) -> CommandResult<Option<String>> {
    state.auth.access_token().await
}

#[tauri::command]
pub async fn auth_sign_out(state: State<'_, AppState>) -> CommandResult<()> {
    state.auth.sign_out().await;
    Ok(())
}

#[tauri::command]
pub async fn import_pick_pdfs(
    app: AppHandle,
    state: State<'_, AppState>,
) -> CommandResult<Vec<PickedFile>> {
    #[cfg(feature = "e2e")]
    if let Some(paths) = crate::import::e2e_picked_paths() {
        return Ok(state.imports.register_picked(paths));
    }
    let (sender, receiver) = oneshot::channel();
    let mut dialog = app
        .dialog()
        .file()
        .set_title("Import PDFs")
        .add_filter("PDF documents", &["pdf"]);
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        dialog = dialog.set_parent(&window);
    }
    dialog.pick_files(move |files| {
        let _ = sender.send(files);
    });
    let paths = receiver
        .await
        .ok()
        .flatten()
        .unwrap_or_default()
        .into_iter()
        .filter_map(|file| file.into_path().ok())
        .collect();
    let imports = state.imports.clone();
    Ok(
        tokio::task::spawn_blocking(move || imports.register_picked(paths))
            .await
            .unwrap_or_default(),
    )
}

#[tauri::command]
pub async fn import_read(state: State<'_, AppState>, token: String) -> CommandResult<Response> {
    let imports = state.imports.clone();
    tokio::task::spawn_blocking(move || imports.read(&token))
        .await
        .map_err(|_| CommandError::new("unreadable", "The file could not be read."))?
        .map(Response::new)
}

#[tauri::command]
pub fn import_discard(state: State<'_, AppState>, tokens: Vec<String>) {
    state.imports.discard(&tokens);
}

// Async, so a slow notification service never holds up the window.
#[tauri::command]
pub async fn notify(app: AppHandle, title: String, body: String) -> bool {
    let Some(window) = app.get_webview_window(MAIN_WINDOW) else {
        return false;
    };
    if window.is_focused().unwrap_or(true) {
        return false;
    }
    let title = plain_text(&title, MAX_TITLE_CHARS);
    if title.is_empty() {
        return false;
    }
    match app
        .notification()
        .builder()
        .title(title)
        .body(plain_text(&body, MAX_BODY_CHARS))
        .show()
    {
        Ok(()) => true,
        Err(error) => {
            log::warn!("the notification could not be shown: {error}");
            false
        }
    }
}

#[tauri::command]
pub async fn update_check(
    app: AppHandle,
    state: State<'_, AppState>,
) -> CommandResult<Option<UpdateInfo>> {
    state.updates.check(&app).await
}

#[tauri::command]
pub async fn update_install(app: AppHandle, state: State<'_, AppState>) -> CommandResult<()> {
    state.updates.install(&app).await
}

#[tauri::command]
pub async fn diagnostics(app: AppHandle, state: State<'_, AppState>) -> CommandResult<String> {
    let log_dir = paths::log_dir(&app);
    let log = tokio::task::spawn_blocking(move || diagnostics::recent_log(&log_dir))
        .await
        .unwrap_or_default();
    let vault = state.auth.vault().clone();
    let credential_store = tokio::task::spawn_blocking(move || vault.store_available())
        .await
        .unwrap_or(false);
    let version = app.package_info().version.to_string();
    let webview = tauri::webview_version().unwrap_or_else(|_| "unknown".to_owned());
    Ok(diagnostics::report(&ReportFacts {
        version: &version,
        platform: platform(),
        arch: std::env::consts::ARCH,
        webview: &webview,
        server: state.server.as_deref(),
        signed_in: state.auth.signed_in().await,
        credential_store,
        previous_run: state.recovered,
        log,
    }))
}

#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Level {
    Error,
    Warn,
    Info,
}

#[tauri::command]
pub fn log_event(state: State<'_, AppState>, level: Level, message: String) {
    if !state.frontend_events.allow() {
        return;
    }
    let message = diagnostics::frontend_message(&message);
    match level {
        Level::Error => log::error!(target: "webview", "{message}"),
        Level::Warn => log::warn!(target: "webview", "{message}"),
        Level::Info => log::info!(target: "webview", "{message}"),
    }
}

/// Every command, for the invoke handler and the permission check in tests.
pub const COMMANDS: [&str; 15] = [
    "app_info",
    "server_get",
    "server_set",
    "server_clear",
    "auth_sign_in",
    "auth_access_token",
    "auth_sign_out",
    "import_pick_pdfs",
    "import_read",
    "import_discard",
    "notify",
    "update_check",
    "update_install",
    "diagnostics",
    "log_event",
];
