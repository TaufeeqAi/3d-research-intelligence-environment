//! The one server the app talks to: validated, normalized and stored in the app's configuration
//! directory as `server.json` (ADR-029, "Server connection").

use std::fs;
use std::io;
use std::net::IpAddr;
use std::path::{Path, PathBuf};

use serde::{Deserialize, Serialize};
use url::{Host, Url};

use crate::error::CommandError;

const SERVER_FILE: &str = "server.json";

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct ServerConfig {
    pub origin: String,
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum AddressError {
    #[error("Enter the server address, for example https://research.example.org.")]
    Empty,
    #[error(
        "This is not a server address. Enter only the address, for example https://research.example.org."
    )]
    Invalid,
    #[error("Enter only the server's address, without a path, query or user name.")]
    NotAnOrigin,
    #[error(
        "The address must start with https://. Plain http:// is allowed only for a server on this computer."
    )]
    Insecure,
}

impl From<AddressError> for CommandError {
    fn from(error: AddressError) -> Self {
        let code = match error {
            AddressError::Insecure => "insecure_address",
            _ => "invalid_address",
        };
        CommandError::new(code, error.to_string())
    }
}

/// Whether a host is this computer: `localhost`, an IPv4 loopback address or `[::1]`.
pub fn is_loopback_host(host: &Host<&str>) -> bool {
    match host {
        Host::Domain(name) => name.eq_ignore_ascii_case("localhost"),
        Host::Ipv4(address) => IpAddr::V4(*address).is_loopback(),
        Host::Ipv6(address) => IpAddr::V6(*address).is_loopback(),
    }
}

/// Turns what the person typed into an origin such as `https://research.example.org`.
///
/// The scheme and host are lowercased, a default port and a trailing slash are dropped. An
/// address typed without a scheme gets `https://`, or `http://` for this computer. `http` is
/// refused for any other host; paths, queries, fragments and user names are refused.
pub fn normalize_origin(input: &str) -> Result<String, AddressError> {
    let typed = input.trim();
    if typed.is_empty() {
        return Err(AddressError::Empty);
    }
    let with_scheme = if typed.contains("://") {
        typed.to_owned()
    } else {
        let probe = Url::parse(&format!("http://{typed}")).map_err(|_| AddressError::Invalid)?;
        let local = probe.host().is_some_and(|host| is_loopback_host(&host));
        format!("{}://{typed}", if local { "http" } else { "https" })
    };
    let url = Url::parse(&with_scheme).map_err(|_| AddressError::Invalid)?;
    let host = url.host().ok_or(AddressError::Invalid)?;
    match url.scheme() {
        "https" => {}
        "http" if is_loopback_host(&host) => {}
        "http" => return Err(AddressError::Insecure),
        _ => return Err(AddressError::Invalid),
    }
    if !url.username().is_empty() || url.password().is_some() {
        return Err(AddressError::NotAnOrigin);
    }
    if url.query().is_some() || url.fragment().is_some() || !matches!(url.path(), "" | "/") {
        return Err(AddressError::NotAnOrigin);
    }
    Ok(url.origin().ascii_serialization())
}

fn server_file(config_dir: &Path) -> PathBuf {
    config_dir.join(SERVER_FILE)
}

/// The stored server, or None. A damaged or invalid file counts as none, so the app opens the
/// Connect page instead of failing to start.
pub fn load(config_dir: &Path) -> Option<ServerConfig> {
    let text = fs::read_to_string(server_file(config_dir)).ok()?;
    match serde_json::from_str::<ServerConfig>(&text) {
        Ok(stored) => match normalize_origin(&stored.origin) {
            Ok(origin) => Some(ServerConfig { origin }),
            Err(error) => {
                log::warn!("ignoring the stored server address: {error}");
                None
            }
        },
        Err(error) => {
            log::warn!("ignoring a damaged server setting: {error}");
            None
        }
    }
}

pub fn save(config_dir: &Path, server: &ServerConfig) -> io::Result<()> {
    fs::create_dir_all(config_dir)?;
    let text = serde_json::to_string_pretty(server).map_err(io::Error::other)?;
    // Write then rename, so a crash never leaves half a file behind.
    let temporary = config_dir.join(format!("{SERVER_FILE}.tmp"));
    fs::write(&temporary, text)?;
    fs::rename(temporary, server_file(config_dir))
}

pub fn clear(config_dir: &Path) -> io::Result<()> {
    match fs::remove_file(server_file(config_dir)) {
        Err(error) if error.kind() != io::ErrorKind::NotFound => Err(error),
        _ => Ok(()),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn ok(input: &str) -> String {
        normalize_origin(input).unwrap_or_else(|error| panic!("{input}: {error}"))
    }

    #[test]
    fn https_addresses_become_origins() {
        assert_eq!(
            ok("https://Research.Example.org"),
            "https://research.example.org"
        );
        assert_eq!(
            ok("HTTPS://research.example.org/"),
            "https://research.example.org"
        );
        assert_eq!(
            ok("  https://research.example.org:443/ "),
            "https://research.example.org"
        );
        assert_eq!(
            ok("https://research.example.org:8443"),
            "https://research.example.org:8443"
        );
        assert_eq!(ok("research.example.org"), "https://research.example.org");
    }

    #[test]
    fn plain_http_is_only_for_this_computer() {
        assert_eq!(ok("http://127.0.0.1:8000"), "http://127.0.0.1:8000");
        assert_eq!(ok("http://LOCALHOST:8000/"), "http://localhost:8000");
        assert_eq!(ok("http://[::1]:8000"), "http://[::1]:8000");
        assert_eq!(ok("http://127.0.0.1:80"), "http://127.0.0.1");
        assert_eq!(ok("127.0.0.1:8000"), "http://127.0.0.1:8000");
        assert_eq!(
            normalize_origin("http://research.example.org"),
            Err(AddressError::Insecure)
        );
        assert_eq!(
            normalize_origin("http://10.0.0.5:8000"),
            Err(AddressError::Insecure)
        );
    }

    #[test]
    fn anything_but_an_origin_is_refused() {
        for input in [
            "https://research.example.org/api",
            "https://research.example.org/?x=1",
            "https://research.example.org/#top",
            "https://user@research.example.org",
            "https://user:secret@research.example.org",
        ] {
            assert_eq!(
                normalize_origin(input),
                Err(AddressError::NotAnOrigin),
                "{input}"
            );
        }
        for input in [
            "ftp://research.example.org",
            "file:///etc/passwd",
            "javascript:alert(1)",
        ] {
            assert_eq!(
                normalize_origin(input),
                Err(AddressError::Invalid),
                "{input}"
            );
        }
        assert_eq!(normalize_origin("   "), Err(AddressError::Empty));
        assert_eq!(normalize_origin("https://"), Err(AddressError::Invalid));
    }

    #[test]
    fn errors_carry_the_codes_of_the_spec() {
        assert_eq!(
            CommandError::from(AddressError::Insecure).code,
            "insecure_address"
        );
        assert_eq!(
            CommandError::from(AddressError::NotAnOrigin).code,
            "invalid_address"
        );
    }

    #[test]
    fn the_setting_survives_a_round_trip_and_a_damaged_file_is_ignored() {
        let dir =
            std::env::temp_dir().join(format!("research-desktop-server-{}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        assert_eq!(load(&dir), None);

        let server = ServerConfig {
            origin: "https://research.example.org".into(),
        };
        save(&dir, &server).unwrap();
        assert_eq!(load(&dir), Some(server));

        fs::write(dir.join(SERVER_FILE), "{not json").unwrap();
        assert_eq!(load(&dir), None);
        fs::write(dir.join(SERVER_FILE), r#"{"origin":"http://evil.example"}"#).unwrap();
        assert_eq!(load(&dir), None);

        clear(&dir).unwrap();
        clear(&dir).unwrap();
        assert_eq!(load(&dir), None);
        let _ = fs::remove_dir_all(&dir);
    }
}
