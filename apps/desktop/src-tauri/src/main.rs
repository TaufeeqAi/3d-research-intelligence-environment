// Hide the console window on Windows in release builds.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

//! Native shell for the shared web application.
//!
//! Rust owns the application lifecycle and, later, narrowly scoped OS integration (native file
//! dialogs, notifications, updates). Research logic stays in the backend and the web client;
//! it is never duplicated here (docs/adr/0004-tauri-2-desktop-shell.md).

fn main() {
    tauri::Builder::default()
        .run(tauri::generate_context!())
        .expect("failed to start the desktop application");
}
