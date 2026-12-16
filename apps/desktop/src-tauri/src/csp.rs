//! The webview's Content Security Policy, built at start for the stored server
//! (docs/architecture/desktop.md §4). Tauri sends it as a header with every page it serves and
//! adds nonces or hashes for inline scripts and styles when the page has any.

/// The policy for the given server origin; with no server, the webview reaches only the app
/// itself and Tauri's IPC channel.
pub fn content_security_policy(server_origin: Option<&str>) -> String {
    let mut connect = vec!["'self'", "ipc:", "http://ipc.localhost"];
    if let Some(origin) = server_origin {
        connect.push(origin);
    }
    [
        "default-src 'self'".to_owned(),
        "script-src 'self'".to_owned(),
        // The research map lays out graphs in module workers; its text renderer starts its
        // workers from blob URLs.
        "worker-src 'self' blob:".to_owned(),
        "style-src 'self' 'unsafe-inline'".to_owned(),
        "img-src 'self' data: blob:".to_owned(),
        "font-src 'self' data:".to_owned(),
        format!("connect-src {}", connect.join(" ")),
        "object-src 'none'".to_owned(),
        "base-uri 'self'".to_owned(),
        "frame-ancestors 'none'".to_owned(),
        "form-action 'none'".to_owned(),
    ]
    .join("; ")
}

#[cfg(test)]
mod tests {
    use super::*;

    fn directive<'a>(policy: &'a str, name: &str) -> Vec<&'a str> {
        policy
            .split("; ")
            .find_map(|part| part.strip_prefix(&format!("{name} ")))
            .unwrap_or_else(|| panic!("no {name} in {policy}"))
            .split(' ')
            .collect()
    }

    #[test]
    fn the_webview_reaches_only_the_chosen_server() {
        let policy = content_security_policy(Some("https://research.example.org"));

        assert_eq!(
            directive(&policy, "connect-src"),
            [
                "'self'",
                "ipc:",
                "http://ipc.localhost",
                "https://research.example.org"
            ]
        );
        assert_eq!(directive(&policy, "script-src"), ["'self'"]);
        assert_eq!(directive(&policy, "object-src"), ["'none'"]);
        assert_eq!(directive(&policy, "form-action"), ["'none'"]);
        assert!(!policy.contains("https:;") && !policy.contains(" * "));
    }

    #[test]
    fn without_a_server_only_the_app_and_ipc_are_reachable() {
        let policy = content_security_policy(None);

        assert_eq!(
            directive(&policy, "connect-src"),
            ["'self'", "ipc:", "http://ipc.localhost"]
        );
    }

    #[test]
    fn the_static_fallback_in_the_configuration_matches() {
        let config: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let csp = config["app"]["security"]["csp"].as_str().unwrap();

        assert_eq!(csp, content_security_policy(None));
    }
}
