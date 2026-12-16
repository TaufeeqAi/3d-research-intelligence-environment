//! The native menu. Its items only tell the web app what was chosen (`menu://action`); the web
//! app does the work through the same commands as its own buttons.

use tauri::menu::{
    Menu, MenuBuilder, MenuEvent, MenuItemBuilder, PredefinedMenuItem, SubmenuBuilder,
};
use tauri::{AppHandle, Emitter, Runtime};

/// Menu item ids, which are also the `menu://action` payloads.
pub const ACTIONS: [&str; 6] = [
    "import",
    "switch_server",
    "sign_out",
    "check_updates",
    "copy_diagnostics",
    "about",
];

pub fn build<R: Runtime>(app: &AppHandle<R>) -> tauri::Result<Menu<R>> {
    let import = MenuItemBuilder::with_id("import", "Import PDFs…")
        .accelerator("CmdOrCtrl+O")
        .build(app)?;
    let switch_server = MenuItemBuilder::with_id("switch_server", "Switch server…").build(app)?;
    let sign_out = MenuItemBuilder::with_id("sign_out", "Sign out").build(app)?;
    let check_updates =
        MenuItemBuilder::with_id("check_updates", "Check for updates…").build(app)?;
    let copy_diagnostics =
        MenuItemBuilder::with_id("copy_diagnostics", "Copy diagnostics").build(app)?;
    let about = MenuItemBuilder::with_id("about", "About Research Intelligence").build(app)?;

    let mut file = SubmenuBuilder::new(app, "File")
        .item(&import)
        .separator()
        .item(&switch_server)
        .item(&sign_out);
    if !cfg!(target_os = "macos") {
        file = file
            .separator()
            .item(&PredefinedMenuItem::quit(app, Some("Quit"))?);
    }
    // Without an Edit menu, copy and paste shortcuts do not reach the webview on macOS.
    let edit = SubmenuBuilder::new(app, "Edit")
        .undo()
        .redo()
        .separator()
        .cut()
        .copy()
        .paste()
        .select_all()
        .build()?;
    let mut help = SubmenuBuilder::new(app, "Help")
        .item(&check_updates)
        .item(&copy_diagnostics);
    if !cfg!(target_os = "macos") {
        help = help.separator().item(&about);
    }

    let mut menu = MenuBuilder::new(app);
    if cfg!(target_os = "macos") {
        let application = SubmenuBuilder::new(app, "Research Intelligence")
            .item(&about)
            .separator()
            .hide()
            .hide_others()
            .show_all()
            .separator()
            .quit()
            .build()?;
        menu = menu.item(&application);
    }
    menu.item(&file.build()?)
        .item(&edit)
        .item(&help.build()?)
        .build()
}

pub fn handle<R: Runtime>(app: &AppHandle<R>, event: MenuEvent) {
    let id = event.id().as_ref();
    if let Some(action) = ACTIONS.iter().find(|action| **action == id)
        && let Err(error) = app.emit("menu://action", *action)
    {
        log::warn!("the menu action {action} could not be sent: {error}");
    }
}
