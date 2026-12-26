//! Native shell for the shared web application (ADR-004, ADR-019, ADR-029).
//!
//! Rust owns the application lifecycle and narrowly scoped OS integration: the server setting,
//! sign-in tokens, file import, notifications, updates and logs. Research logic stays in the
//! backend and the web client; it is never duplicated here.

// The test hooks, a DevTools port among them, must never reach a release build.
#[cfg(all(feature = "e2e", not(debug_assertions)))]
compile_error!("the e2e feature is for debug test builds only");

pub mod auth;
pub mod commands;
pub mod csp;
pub mod diagnostics;
pub mod error;
pub mod http;
pub mod import;
pub mod menu;
pub mod navigation;
pub mod notify;
pub mod paths;
pub mod server;
pub mod updates;

use std::path::PathBuf;
use std::sync::Arc;
use std::sync::atomic::{AtomicBool, Ordering};
use std::time::Duration;

use tauri::utils::config::Csp;
use tauri::webview::PageLoadEvent;
use tauri::{AppHandle, DragDropEvent, Emitter, Manager, RunEvent, Runtime, WindowEvent};
use tauri_plugin_log::{RotationStrategy, Target, TargetKind};
use time::format_description::well_known::Rfc3339;

use auth::Auth;
use auth::vault::{KeyringStore, Vault};
use diagnostics::{RateLimit, Recovered};
use import::ImportRegistry;
use updates::Updates;

pub const MAIN_WINDOW: &str = "main";

/// What the commands share.
pub struct AppState {
    pub config_dir: PathBuf,
    /// The stored server's origin, fixed for this run (a change restarts the app).
    pub server: Option<String>,
    pub auth: Auth,
    pub imports: Arc<ImportRegistry>,
    pub updates: Updates,
    /// What the previous run left behind, when it did not exit cleanly.
    pub recovered: Option<Recovered>,
    pub frontend_events: RateLimit,
    recovered_sent: AtomicBool,
}

#[derive(Clone, serde::Serialize)]
struct Hover {
    active: bool,
}

fn handle_drag_drop<R: Runtime>(app: &AppHandle<R>, event: &DragDropEvent) {
    let state = app.state::<AppState>();
    match event {
        DragDropEvent::Enter { .. } => {
            let _ = app.emit("import://hover", Hover { active: true });
        }
        DragDropEvent::Leave => {
            let _ = app.emit("import://hover", Hover { active: false });
        }
        DragDropEvent::Drop { paths, .. } => {
            let _ = app.emit("import://hover", Hover { active: false });
            let dropped = state.imports.register_dropped(paths.clone());
            log::info!(
                "{} file(s) dropped, {} refused",
                dropped.accepted.len(),
                dropped.rejected.len()
            );
            let _ = app.emit("import://dropped", dropped);
        }
        _ => {}
    }
}

fn focus_main_window<R: Runtime>(app: &AppHandle<R>) {
    if let Some(window) = app.get_webview_window(MAIN_WINDOW) {
        let _ = window.unminimize();
        let _ = window.show();
        let _ = window.set_focus();
    }
}

fn log_plugin<R: Runtime>() -> tauri::plugin::TauriPlugin<R> {
    let mut builder = tauri_plugin_log::Builder::new()
        .clear_targets()
        .target(Target::new(TargetKind::LogDir {
            file_name: Some(diagnostics::LOG_FILE_NAME.to_owned()),
        }))
        .max_file_size(5 * 1024 * 1024)
        .rotation_strategy(RotationStrategy::KeepSome(5))
        .level(log::LevelFilter::Info)
        .format(|out, message, record| {
            let now = time::OffsetDateTime::now_utc()
                .format(&Rfc3339)
                .unwrap_or_default();
            out.finish(format_args!(
                "{now} {} {} {}",
                record.level(),
                record.target(),
                diagnostics::redact(&message.to_string())
            ))
        });
    if cfg!(debug_assertions) {
        builder = builder.target(Target::new(TargetKind::Stdout));
    }
    builder.build()
}

/// End-to-end test builds: the WebView2 browser arguments that open a DevTools port on the
/// loopback port the test names in RESEARCH_DESKTOP_E2E_DEVTOOLS_PORT, so on Windows the
/// WebDriver attaches to the app the test started. msedgedriver's own way, a port asked for
/// through WEBVIEW2_ADDITIONAL_BROWSER_ARGUMENTS, is not honoured on GitHub's Windows
/// runners. Other platforms ignore these arguments.
#[cfg(feature = "e2e")]
fn e2e_devtools_arguments(port: Option<&str>) -> Option<String> {
    // wry's own arguments, which a window's browser arguments replace.
    const WRY_DEFAULTS: &str = "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection";
    let port = port?.trim().parse::<u16>().ok().filter(|port| *port != 0)?;
    Some(format!("{WRY_DEFAULTS} --remote-debugging-port={port}"))
}

/// Starts the app. The CSP is set here, before Tauri starts, for the stored server.
pub fn run() {
    http::install_crypto_provider();
    let mut context = tauri::generate_context!();
    let config_dir = paths::config_dir_before_start(&context.config().identifier);
    let server = server::load(&config_dir).map(|stored| stored.origin);
    context.config_mut().app.security.csp =
        Some(Csp::Policy(csp::content_security_policy(server.as_deref())));
    #[cfg(feature = "e2e")]
    if let Some(arguments) = e2e_devtools_arguments(
        std::env::var("RESEARCH_DESKTOP_E2E_DEVTOOLS_PORT")
            .ok()
            .as_deref(),
    ) {
        for window in &mut context.config_mut().app.windows {
            window.additional_browser_args = Some(arguments.clone());
        }
    }

    let app = tauri::Builder::default()
        // First, so a second launch only focuses the running app.
        .plugin(tauri_plugin_single_instance::init(
            |app, _arguments, _cwd| {
                focus_main_window(app);
            },
        ))
        .plugin(log_plugin())
        .plugin(navigation::plugin())
        .plugin(tauri_plugin_window_state::Builder::default().build())
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_updater::Builder::new().build())
        .setup(move |app| {
            let handle = app.handle().clone();
            let log_dir = paths::log_dir(&handle);
            diagnostics::install_panic_hook(log_dir.clone());
            let recovered = diagnostics::begin_run(&log_dir);
            if let Some(previous) = recovered {
                log::warn!(
                    "the previous run did not exit cleanly (crashed: {})",
                    previous.crashed
                );
            }
            let resolved = paths::config_dir(&handle);
            if resolved != config_dir {
                log::warn!(
                    "the configuration directory differs from the one read at start: {}",
                    resolved.display()
                );
            }
            log::info!(
                "started version {} on {} (server: {})",
                handle.package_info().version,
                commands::platform(),
                server.as_deref().unwrap_or("none")
            );
            let vault = Vault::new(Arc::new(KeyringStore::platform()));
            app.manage(AppState {
                auth: Auth::new(
                    http::client(),
                    config_dir.clone(),
                    server.clone(),
                    vault,
                    auth::system_browser(),
                ),
                config_dir: config_dir.clone(),
                server: server.clone(),
                imports: Arc::new(ImportRegistry::default()),
                updates: Updates::default(),
                recovered,
                frontend_events: RateLimit::new(30, Duration::from_secs(60)),
                recovered_sent: AtomicBool::new(false),
            });

            app.set_menu(menu::build(&handle)?)?;
            app.on_menu_event(menu::handle);

            if !cfg!(feature = "e2e") {
                tauri::async_runtime::spawn(async move {
                    tokio::time::sleep(updates::FIRST_CHECK_DELAY).await;
                    loop {
                        let state = handle.state::<AppState>();
                        state.updates.check_and_announce(&handle).await;
                        tokio::time::sleep(updates::CHECK_INTERVAL).await;
                    }
                });
            }
            Ok(())
        })
        .on_window_event(|window, event| {
            if let WindowEvent::DragDrop(drag) = event {
                handle_drag_drop(window.app_handle(), drag);
            }
        })
        .on_page_load(|webview, payload| {
            if payload.event() != PageLoadEvent::Finished {
                return;
            }
            let app = webview.app_handle().clone();
            let state = app.state::<AppState>();
            let Some(recovered) = state.recovered else {
                return;
            };
            if state.recovered_sent.swap(true, Ordering::SeqCst) {
                return;
            }
            // Give the web app a moment to start listening.
            tauri::async_runtime::spawn(async move {
                tokio::time::sleep(Duration::from_secs(2)).await;
                let _ = app.emit("app://recovered", recovered);
            });
        })
        .invoke_handler(tauri::generate_handler![
            commands::app_info,
            commands::server_get,
            commands::server_set,
            commands::server_clear,
            commands::auth_sign_in,
            commands::auth_access_token,
            commands::auth_sign_out,
            commands::import_pick_pdfs,
            commands::import_read,
            commands::import_discard,
            commands::notify,
            commands::update_check,
            commands::update_install,
            commands::diagnostics,
            commands::log_event,
        ])
        .build(context)
        .expect("failed to start the desktop application");

    app.run(|app, event| {
        if let RunEvent::Exit = event {
            diagnostics::end_run(&paths::log_dir(app));
        }
    });
}

#[cfg(test)]
mod tests {
    use super::*;

    fn granted() -> Vec<String> {
        let capability: serde_json::Value =
            serde_json::from_str(include_str!("../capabilities/default.json")).unwrap();
        capability["permissions"]
            .as_array()
            .unwrap()
            .iter()
            .map(|permission| permission.as_str().unwrap().to_owned())
            .collect()
    }

    #[test]
    fn every_command_is_granted_by_name_and_nothing_else_is() {
        let mut expected: Vec<String> = commands::COMMANDS
            .iter()
            .map(|command| format!("allow-{}", command.replace('_', "-")))
            .collect();
        expected.extend([
            "core:event:allow-listen".into(),
            "core:event:allow-unlisten".into(),
        ]);
        expected.sort();
        let mut granted = granted();
        granted.sort();

        assert_eq!(granted, expected);
    }

    #[test]
    fn the_build_manifest_declares_every_command() {
        let build = include_str!("../build.rs");
        for command in commands::COMMANDS {
            assert!(
                build.contains(&format!("\"{command}\"")),
                "{command} missing in build.rs"
            );
        }
    }

    #[cfg(feature = "e2e")]
    #[test]
    fn a_test_build_opens_the_devtools_port_it_is_given_and_keeps_wry_defaults() {
        assert_eq!(
            e2e_devtools_arguments(Some("9222")).as_deref(),
            Some(
                "--disable-features=msWebOOUI,msPdfOOUI,msSmartScreenProtection \
                 --remote-debugging-port=9222"
            )
        );
        for refused in [None, Some(""), Some("0"), Some("70000"), Some("9222 --x")] {
            assert_eq!(e2e_devtools_arguments(refused), None, "{refused:?}");
        }
    }

    #[test]
    fn the_menu_actions_are_the_documented_ones() {
        assert_eq!(
            menu::ACTIONS,
            [
                "import",
                "switch_server",
                "sign_out",
                "check_updates",
                "copy_diagnostics",
                "about"
            ]
        );
    }
}
