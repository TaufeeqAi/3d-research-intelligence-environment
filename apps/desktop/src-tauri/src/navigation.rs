//! Where the main window may go (docs/architecture/desktop.md §4). The CSP says which servers a
//! page may talk to, but not which page the window shows: a script that got into the page could
//! open `https://elsewhere.example/?token=...` and take an access token with it, and a page from
//! elsewhere would look like this app, with no address bar to tell them apart. So the window
//! shows pages of the app and nothing else. New windows are refused by Tauri itself.

use tauri::plugin::{Builder, TauriPlugin};
use tauri::{Manager, Runtime, Url};

/// Where Tauri serves the app's own pages.
#[cfg(windows)]
const APP_ORIGIN: (&str, &str) = ("http", "tauri.localhost");
#[cfg(not(windows))]
const APP_ORIGIN: (&str, &str) = ("tauri", "localhost");

/// Whether the URL is a page of the app: from the binary, or from the development server when
/// there is one.
fn is_app_page(url: &Url, dev_server: Option<&Url>) -> bool {
    match url.scheme() {
        // Files the app writes for the person ("Export") are blobs of its own origin.
        "blob" => Url::parse(url.path())
            .is_ok_and(|inner| inner.scheme() != "blob" && is_app_page(&inner, dev_server)),
        "about" => url.as_str() == "about:blank",
        scheme => {
            let of_the_app = (scheme, url.host_str().unwrap_or_default()) == APP_ORIGIN
                && url.port().is_none()
                && url.username().is_empty()
                && url.password().is_none();
            of_the_app || dev_server.is_some_and(|server| server.origin() == url.origin())
        }
    }
}

/// Stops every navigation of the window to a page that is not the app's.
pub fn plugin<R: Runtime>() -> TauriPlugin<R> {
    Builder::new("navigation")
        .on_navigation(|webview, url| {
            let dev_server = if tauri::is_dev() {
                webview.config().build.dev_url.as_ref()
            } else {
                None
            };
            let allowed = is_app_page(url, dev_server);
            if !allowed {
                // The host only: the rest of the address may be what somebody tried to take out.
                log::warn!(
                    "stopped the window from leaving the app for {}",
                    url.host_str().unwrap_or(url.scheme())
                );
            }
            allowed
        })
        .build()
}

#[cfg(test)]
mod tests {
    use super::*;

    fn allowed(url: &str, dev_server: Option<&str>) -> bool {
        let dev_server = dev_server.map(|server| Url::parse(server).unwrap());
        is_app_page(&Url::parse(url).unwrap(), dev_server.as_ref())
    }

    fn app(rest: &str) -> String {
        format!("{}://{}{rest}", APP_ORIGIN.0, APP_ORIGIN.1)
    }

    #[test]
    fn the_window_shows_the_pages_and_files_of_the_app() {
        for url in [
            app("/"),
            app("/index.html"),
            app("/workspaces/1/projects/2?tab=answers#top"),
            format!("blob:{}", app("/0b9b1c62-8f0e-4b3a-9f55-0a3a3a3a3a3a")),
            "about:blank".to_owned(),
        ] {
            assert!(allowed(&url, None), "{url}");
        }
    }

    #[test]
    fn the_window_does_not_leave_the_app() {
        for url in [
            "https://elsewhere.example/?token=secret".to_owned(),
            "http://localhost:5173/".to_owned(),
            "http://127.0.0.1:8000/".to_owned(),
            "file:///etc/passwd".to_owned(),
            "data:text/html,<h1>Sign in</h1>".to_owned(),
            "about:srcdoc".to_owned(),
            "blob:https://elsewhere.example/1".to_owned(),
            format!("blob:blob:{}", app("/1")),
            format!("{}://{}.elsewhere.example/", APP_ORIGIN.0, APP_ORIGIN.1),
            format!("{}://elsewhere.example/{}", APP_ORIGIN.0, APP_ORIGIN.1),
            format!("{}://{}:8080/", APP_ORIGIN.0, APP_ORIGIN.1),
            format!("{}://name:secret@{}/", APP_ORIGIN.0, APP_ORIGIN.1),
        ] {
            assert!(!allowed(&url, None), "{url}");
        }
    }

    #[test]
    fn the_development_server_is_part_of_the_app_only_when_there_is_one() {
        let server = Some("http://localhost:5173");
        assert!(allowed("http://localhost:5173/sign-in", server));
        assert!(!allowed("http://localhost:5174/", server));
        assert!(!allowed("http://localhost:5173/", None));
        assert!(!allowed("https://elsewhere.example/", server));
    }

    #[test]
    fn the_rule_is_in_force() {
        // The app cannot be started in a unit test; without the plugin the rule does nothing.
        assert!(include_str!("lib.rs").contains(".plugin(navigation::plugin())"));
    }
}
