//! Signed updates (ADR-029, "Updates and releases"). The updater plugin is driven from Rust:
//! it downloads the manifest of the latest release, and refuses any bundle whose signature does
//! not match the public key built into the app.

use std::sync::Mutex as StdMutex;
use std::time::Duration;

use serde::Serialize;
use tauri::{AppHandle, Emitter, Runtime};
use tauri_plugin_updater::{Update, UpdaterExt};
use time::format_description::well_known::Rfc3339;
use tokio::sync::Mutex;

use crate::error::{CommandError, CommandResult};

pub const FIRST_CHECK_DELAY: Duration = Duration::from_secs(10);
pub const CHECK_INTERVAL: Duration = Duration::from_secs(6 * 60 * 60);

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct UpdateInfo {
    pub version: String,
    pub notes: Option<String>,
    pub date: Option<String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
pub struct Progress {
    pub downloaded: u64,
    pub total: Option<u64>,
}

impl UpdateInfo {
    fn of(update: &Update) -> Self {
        Self {
            version: update.version.clone(),
            notes: update.body.clone().filter(|notes| !notes.trim().is_empty()),
            date: update.date.and_then(|date| date.format(&Rfc3339).ok()),
        }
    }
}

#[derive(Default)]
pub struct Updates {
    /// The update found by the last check, installed by `update_install`.
    pending: Mutex<Option<Update>>,
    /// The version last announced with `update://available`, so it is announced once.
    announced: StdMutex<Option<String>>,
}

fn check_failed(error: tauri_plugin_updater::Error) -> CommandError {
    log::warn!("the update check failed: {error}");
    CommandError::new(
        "update_unavailable",
        "Updates could not be checked now. Try again later.",
    )
}

impl Updates {
    pub async fn check<R: Runtime>(&self, app: &AppHandle<R>) -> CommandResult<Option<UpdateInfo>> {
        let update = app
            .updater()
            .map_err(check_failed)?
            .check()
            .await
            .map_err(check_failed)?;
        let info = update.as_ref().map(UpdateInfo::of);
        *self.pending.lock().await = update;
        Ok(info)
    }

    /// Checks in the background and announces a new version once.
    pub async fn check_and_announce<R: Runtime>(&self, app: &AppHandle<R>) {
        let Ok(Some(info)) = self.check(app).await else {
            return;
        };
        let mut announced = self.announced.lock().expect("announced lock");
        if announced.as_deref() == Some(info.version.as_str()) {
            return;
        }
        *announced = Some(info.version.clone());
        drop(announced);
        log::info!("update {} is available", info.version);
        if let Err(error) = app.emit("update://available", info) {
            log::warn!("the update announcement failed: {error}");
        }
    }

    /// Downloads, verifies and installs the pending update, then restarts.
    pub async fn install<R: Runtime>(&self, app: &AppHandle<R>) -> CommandResult<()> {
        let pending = self.pending.lock().await.take();
        let update = match pending {
            Some(update) => update,
            None => app
                .updater()
                .map_err(check_failed)?
                .check()
                .await
                .map_err(check_failed)?
                .ok_or_else(|| CommandError::new("no_update", "This is the latest version."))?,
        };
        let progress_app = app.clone();
        let mut downloaded: u64 = 0;
        update
            .download_and_install(
                move |chunk, total| {
                    downloaded += chunk as u64;
                    let _ = progress_app.emit("update://progress", Progress { downloaded, total });
                },
                || log::info!("the update was downloaded and verified"),
            )
            .await
            .map_err(|error| {
                log::error!("the update could not be installed: {error}");
                let verification = matches!(
                    error,
                    tauri_plugin_updater::Error::Minisign(_)
                        | tauri_plugin_updater::Error::Base64(_)
                        | tauri_plugin_updater::Error::SignatureUtf8(_)
                );
                if verification {
                    CommandError::new(
                        "invalid_signature",
                        "The update was refused because its signature could not be verified.",
                    )
                } else {
                    CommandError::new(
                        "update_failed",
                        "The update could not be installed. Try again later.",
                    )
                }
            })?;
        log::info!("restarting into version {}", update.version);
        crate::diagnostics::end_run(&crate::paths::log_dir(app));
        app.restart();
    }
}

#[cfg(test)]
mod tests {
    //! The updater accepts a bundle only when its minisign signature verifies against the public
    //! key in tauri.conf.json. These tests use the same verification crate the plugin uses,
    //! decoding keys and signatures the way it does (base64 of the minisign text).

    use base64::Engine;
    use base64::engine::general_purpose::STANDARD;
    use minisign_verify::{PublicKey, Signature};

    // A throwaway key pair made only for these tests; its secret key was discarded.
    const TEST_PUBLIC_KEY: &str = include_str!("../tests/fixtures/updater-test.key.pub");
    const BUNDLE: &[u8] = include_bytes!("../tests/fixtures/update-bundle.bin");
    const BUNDLE_SIGNATURE: &str = include_str!("../tests/fixtures/update-bundle.bin.sig");

    fn decode(base64_text: &str) -> String {
        String::from_utf8(STANDARD.decode(base64_text.trim()).unwrap()).unwrap()
    }

    fn verifies(public_key: &str, bundle: &[u8], signature: &str) -> bool {
        let key = PublicKey::decode(&decode(public_key)).unwrap();
        let signature = Signature::decode(&decode(signature)).unwrap();
        key.verify(bundle, &signature, true).is_ok()
    }

    #[test]
    fn a_signed_bundle_verifies() {
        assert!(verifies(TEST_PUBLIC_KEY, BUNDLE, BUNDLE_SIGNATURE));
    }

    #[test]
    fn a_tampered_bundle_is_refused() {
        let mut tampered = BUNDLE.to_vec();
        tampered[BUNDLE.len() / 2] ^= 0x01;

        assert!(!verifies(TEST_PUBLIC_KEY, &tampered, BUNDLE_SIGNATURE));
    }

    #[test]
    fn a_bundle_signed_with_another_key_is_refused() {
        let config: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let release_key = config["plugins"]["updater"]["pubkey"].as_str().unwrap();

        assert!(!verifies(release_key, BUNDLE, BUNDLE_SIGNATURE));
    }

    #[test]
    fn the_configured_key_and_endpoint_are_usable() {
        let config: serde_json::Value =
            serde_json::from_str(include_str!("../tauri.conf.json")).unwrap();
        let updater = &config["plugins"]["updater"];

        let key = decode(updater["pubkey"].as_str().unwrap());
        assert!(key.starts_with("untrusted comment: minisign public key"));
        assert!(PublicKey::decode(&key).is_ok());
        assert_eq!(
            updater["endpoints"],
            serde_json::json!([
                "https://github.com/TaufeeqAi/3d-research-intelligence-environment/releases/latest/download/latest.json"
            ])
        );
        assert_eq!(config["bundle"]["createUpdaterArtifacts"], true);
    }
}
