//! The app's own directories. The configuration directory is needed before Tauri starts (the
//! CSP depends on the stored server), so it is resolved the way Tauri's path resolver does:
//! the platform configuration directory plus the bundle identifier.

use std::path::PathBuf;

use tauri::{AppHandle, Manager, Runtime};

pub fn config_dir_before_start(identifier: &str) -> PathBuf {
    dirs::config_dir()
        .unwrap_or_else(std::env::temp_dir)
        .join(identifier)
}

pub fn config_dir<R: Runtime>(app: &AppHandle<R>) -> PathBuf {
    app.path()
        .app_config_dir()
        .unwrap_or_else(|_| config_dir_before_start(&app.config().identifier))
}

pub fn log_dir<R: Runtime>(app: &AppHandle<R>) -> PathBuf {
    app.path()
        .app_log_dir()
        .unwrap_or_else(|_| config_dir(app).join("logs"))
}
