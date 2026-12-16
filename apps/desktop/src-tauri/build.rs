fn main() {
    // Declaring the app commands gives each an `allow-<command>` permission and puts every
    // command under the capability check: a command not granted in capabilities/default.json
    // cannot be called from the webview (apps/desktop/PERMISSIONS.md).
    tauri_build::try_build(tauri_build::Attributes::new().app_manifest(
        tauri_build::AppManifest::new().commands(&[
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
        ]),
    ))
    .expect("failed to run the Tauri build script");
}
