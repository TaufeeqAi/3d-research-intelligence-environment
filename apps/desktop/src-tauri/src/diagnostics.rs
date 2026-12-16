//! Logs, crash notes and the diagnostics report (ADR-029, "Reliability"). Everything written is
//! redacted: no tokens, codes or authorization headers. Nothing is sent anywhere; the person
//! copies the report if they choose to share it.

use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::{LazyLock, Mutex};
use std::time::{Duration, Instant, SystemTime, UNIX_EPOCH};

use regex::Regex;
use serde::Serialize;

/// The log file name (tauri-plugin-log adds `.log`).
pub const LOG_FILE_NAME: &str = "research-desktop";
const MARKER_FILE: &str = "running.marker";
const CRASHED: &str = "crashed";
const MAX_EVENT_CHARS: usize = 2000;
const REPORT_LOG_LINES: usize = 200;

static SECRETS: LazyLock<Vec<(Regex, &'static str)>> = LazyLock::new(|| {
    vec![
        // Authorization headers and bearer tokens.
        (
            Regex::new(r"(?i)\b(bearer|basic)\s+[A-Za-z0-9._~+/=-]+").unwrap(),
            "$1 [redacted]",
        ),
        // JSON Web Tokens anywhere.
        (
            Regex::new(r"eyJ[A-Za-z0-9_-]*\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]*").unwrap(),
            "[redacted-jwt]",
        ),
        // key=value and "key": "value" pairs of OAuth secrets.
        (
            Regex::new(
                r#"(?i)("?(?:access_token|refresh_token|id_token|code_verifier|client_secret|code|token|password)"?\s*[=:]\s*"?)[^"&\s,}]+"#,
            )
            .unwrap(),
            "$1[redacted]",
        ),
    ]
});

/// Removes secrets from text bound for a log or report.
pub fn redact(text: &str) -> String {
    SECRETS
        .iter()
        .fold(text.to_owned(), |text, (pattern, replacement)| {
            pattern.replace_all(&text, *replacement).into_owned()
        })
}

/// The payload of `app://recovered`.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Recovered {
    pub crashed: bool,
}

/// Marks this run as started. Returns what the previous run left behind, if it did not exit
/// cleanly.
pub fn begin_run(dir: &Path) -> Option<Recovered> {
    let marker = dir.join(MARKER_FILE);
    let previous = fs::read_to_string(&marker).ok().map(|text| Recovered {
        crashed: text.contains(CRASHED),
    });
    if let Err(error) = fs::create_dir_all(dir).and_then(|()| fs::write(&marker, "running")) {
        log::warn!("the run marker could not be written: {error}");
    }
    previous
}

/// Marks this run as ended cleanly.
pub fn end_run(dir: &Path) {
    let _ = fs::remove_file(dir.join(MARKER_FILE));
}

fn unix_seconds() -> u64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|elapsed| elapsed.as_secs())
        .unwrap_or_default()
}

/// Writes a crash note for a panic and flags the run as crashed. Called from the panic hook,
/// so it must not panic itself.
pub fn record_crash(dir: &Path, message: &str) {
    let _ = fs::create_dir_all(dir);
    let note = dir.join(format!("crash-{}.log", unix_seconds()));
    if let Ok(mut file) = fs::File::create(note) {
        let _ = writeln!(
            file,
            "Research Intelligence {} crashed\n{}\n\n{}",
            env!("CARGO_PKG_VERSION"),
            redact(message),
            std::backtrace::Backtrace::force_capture()
        );
    }
    let _ = fs::write(dir.join(MARKER_FILE), CRASHED);
}

/// Installs a panic hook that writes a crash note before the default hook runs.
pub fn install_panic_hook(dir: PathBuf) {
    let default_hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        record_crash(&dir, &info.to_string());
        log::error!("panic: {}", redact(&info.to_string()));
        default_hook(info);
    }));
}

/// Lets through `capacity` events per `window`.
pub struct RateLimit {
    capacity: usize,
    window: Duration,
    seen: Mutex<Vec<Instant>>,
}

impl RateLimit {
    pub fn new(capacity: usize, window: Duration) -> Self {
        Self {
            capacity,
            window,
            seen: Mutex::new(Vec::new()),
        }
    }

    pub fn allow(&self) -> bool {
        let now = Instant::now();
        let mut seen = self.seen.lock().expect("rate limit lock");
        seen.retain(|at| now.duration_since(*at) < self.window);
        if seen.len() >= self.capacity {
            return false;
        }
        seen.push(now);
        true
    }
}

/// A frontend event cut to size and redacted, ready for the log.
pub fn frontend_message(message: &str) -> String {
    let cut: String = message.chars().take(MAX_EVENT_CHARS).collect();
    let suffix = if message.chars().count() > MAX_EVENT_CHARS {
        " [cut]"
    } else {
        ""
    };
    redact(&format!("{cut}{suffix}"))
}

/// The last lines of the current log file.
pub fn recent_log(log_dir: &Path) -> Vec<String> {
    let path = log_dir.join(format!("{LOG_FILE_NAME}.log"));
    let Ok(text) = fs::read_to_string(path) else {
        return Vec::new();
    };
    let lines: Vec<&str> = text.lines().collect();
    lines[lines.len().saturating_sub(REPORT_LOG_LINES)..]
        .iter()
        .map(|line| redact(line))
        .collect()
}

pub struct ReportFacts<'a> {
    pub version: &'a str,
    pub platform: &'a str,
    pub arch: &'a str,
    pub webview: &'a str,
    pub server: Option<&'a str>,
    pub signed_in: bool,
    pub credential_store: bool,
    pub previous_run: Option<Recovered>,
    pub log: Vec<String>,
}

pub fn report(facts: &ReportFacts<'_>) -> String {
    let previous = match facts.previous_run {
        None => "ended cleanly",
        Some(Recovered { crashed: true }) => "crashed",
        Some(Recovered { crashed: false }) => "did not exit cleanly",
    };
    let mut text = format!(
        "Research Intelligence desktop diagnostics\n\
         App version: {}\nPlatform: {} ({})\nWebview: {}\nServer: {}\nSigned in: {}\n\
         Credential store: {}\nPrevious run: {}\n\nRecent log:\n",
        facts.version,
        facts.platform,
        facts.arch,
        facts.webview,
        facts.server.unwrap_or("none"),
        if facts.signed_in { "yes" } else { "no" },
        if facts.credential_store {
            "available"
        } else {
            "unavailable (sessions end when the app closes)"
        },
        previous,
    );
    if facts.log.is_empty() {
        text.push_str("(empty)\n");
    }
    for line in &facts.log {
        text.push_str(line);
        text.push('\n');
    }
    redact(&text)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn tokens_codes_and_headers_are_redacted() {
        let jwt = "eyJhbGciOiJSUzI1NiJ9.eyJzdWIiOiIxMjMifQ.c2lnbmF0dXJl";
        let cases = [
            (
                format!("Authorization: Bearer {jwt}"),
                "Authorization: Bearer [redacted]",
            ),
            (format!("token {jwt} here"), "token [redacted-jwt] here"),
            (
                "GET /callback?code=abc123&state=xyz".to_owned(),
                "GET /callback?code=[redacted]&state=xyz",
            ),
            (
                r#"{"access_token":"a1","refresh_token": "r2","expires_in":30}"#.to_owned(),
                r#"{"access_token":"[redacted]","refresh_token": "[redacted]","expires_in":30}"#,
            ),
            (
                "grant_type=refresh_token&refresh_token=r-9&client_id=desk".to_owned(),
                "grant_type=refresh_token&refresh_token=[redacted]&client_id=desk",
            ),
            (
                "code_verifier=v1 password=hunter2".to_owned(),
                "code_verifier=[redacted] password=[redacted]",
            ),
            ("nothing secret here".to_owned(), "nothing secret here"),
        ];
        for (input, expected) in cases {
            assert_eq!(redact(&input), expected, "{input}");
        }
    }

    #[test]
    fn an_unclean_exit_and_a_crash_are_noticed_on_the_next_start() {
        let dir =
            std::env::temp_dir().join(format!("research-desktop-runs-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);

        assert_eq!(begin_run(&dir), None);
        end_run(&dir);
        assert_eq!(begin_run(&dir), None);
        // No end_run: the process was killed.
        assert_eq!(begin_run(&dir), Some(Recovered { crashed: false }));
        record_crash(&dir, "panicked at 'refresh_token=r1'");
        assert_eq!(begin_run(&dir), Some(Recovered { crashed: true }));
        end_run(&dir);
        assert_eq!(begin_run(&dir), None);

        let note = fs::read_dir(&dir)
            .unwrap()
            .filter_map(Result::ok)
            .find(|entry| entry.file_name().to_string_lossy().starts_with("crash-"))
            .unwrap();
        let text = fs::read_to_string(note.path()).unwrap();
        assert!(text.contains("refresh_token=[redacted]"));
        assert!(!text.contains("r1'"));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn frontend_events_are_rate_limited_cut_and_redacted() {
        let limit = RateLimit::new(3, Duration::from_secs(60));
        assert_eq!((0..5).filter(|_| limit.allow()).count(), 3);

        let long = "x".repeat(MAX_EVENT_CHARS + 10);
        assert!(frontend_message(&long).ends_with(" [cut]"));
        assert_eq!(frontend_message("Bearer abc"), "Bearer [redacted]");
    }

    #[test]
    fn the_report_names_the_facts_without_secrets() {
        let text = report(&ReportFacts {
            version: "0.2.0",
            platform: "linux",
            arch: "x86_64",
            webview: "2.44",
            server: Some("https://research.example.org"),
            signed_in: true,
            credential_store: false,
            previous_run: Some(Recovered { crashed: true }),
            log: vec!["sent Bearer abc.def".into()],
        });

        assert!(text.contains("App version: 0.2.0"));
        assert!(text.contains("Server: https://research.example.org"));
        assert!(text.contains("Credential store: unavailable"));
        assert!(text.contains("Previous run: crashed"));
        assert!(text.contains("Bearer [redacted]"));
    }
}
