//! Desktop sign-in (ADR-029, docs/architecture/desktop.md §5): the system browser, a loopback
//! redirect, PKCE, and tokens held by Rust. The webview only ever receives short-lived access
//! tokens; the refresh token stays in the OS credential store.

pub mod loopback;
pub mod oidc;
pub mod vault;

use std::fs;
use std::path::PathBuf;
use std::sync::atomic::{AtomicU64, Ordering};
use std::sync::{Arc, Mutex as StdMutex};
use std::time::{Duration, Instant};

use serde::{Deserialize, Serialize};
use time::OffsetDateTime;
use time::format_description::well_known::Rfc3339;
use tokio::sync::{Mutex, oneshot};

use crate::error::{CommandError, CommandResult};
use loopback::{CallbackError, Loopback};
use oidc::{OidcError, Pkce, Provider, TokenResponse};
use vault::{StoreError, Vault};

/// How long the browser may take to come back.
pub const SIGN_IN_TIMEOUT: Duration = Duration::from_secs(5 * 60);
/// An access token this close to expiry is refreshed before it is handed out.
pub const REFRESH_MARGIN: Duration = Duration::from_secs(60);
/// Lifetime assumed when the provider does not say.
const DEFAULT_LIFETIME: Duration = Duration::from_secs(300);
/// Bounds on the lifetime believed, whatever the provider says (a huge `expires_in` would
/// overflow the clocks).
const MIN_LIFETIME: Duration = Duration::from_secs(5);
const MAX_LIFETIME: Duration = Duration::from_secs(24 * 60 * 60);
/// How long a sign-out waits for the provider's address when it has to look it up.
const SIGN_OUT_LOOKUP: Duration = Duration::from_secs(5);
/// Names the stored session (no secrets) so it can be found again after a restart.
const SESSION_FILE: &str = "session.json";

/// Opens a URL in the person's browser.
pub type Browser = Arc<dyn Fn(&str) -> Result<(), String> + Send + Sync>;

pub fn system_browser() -> Browser {
    Arc::new(|url: &str| open::that_detached(url).map_err(|error| error.to_string()))
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct SignedIn {
    /// When the access token expires (RFC 3339).
    pub expires_at: String,
    /// Whether the session was saved in the OS credential store; false means it ends when the
    /// app closes.
    pub persisted: bool,
}

/// Where the refresh token is filed: the server, the provider and the client.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
struct SessionRecord {
    origin: String,
    issuer: String,
    client_id: String,
}

impl SessionRecord {
    fn account(&self) -> String {
        format!("{}|{}|{}", self.origin, self.issuer, self.client_id)
    }

    /// Whether this provider and client are the ones that issued the stored token.
    fn issued_by(&self, provider: &Provider) -> bool {
        provider.sign_in.issuer == self.issuer && provider.client_id() == self.client_id
    }
}

/// When an access token stops being handed out. Both clocks are kept: the monotonic one stands
/// still while the computer sleeps (Linux, macOS), and the wall clock can be set back. The token
/// counts as fresh only while both say so.
#[derive(Debug, Clone, Copy)]
struct Expiry {
    wall: OffsetDateTime,
    monotonic: Instant,
}

impl Expiry {
    fn after(lifetime: Duration) -> Self {
        Self {
            wall: OffsetDateTime::now_utc() + lifetime,
            monotonic: Instant::now() + lifetime,
        }
    }

    fn fresh(&self, margin: Duration) -> bool {
        self.monotonic > Instant::now() + margin && self.wall > OffsetDateTime::now_utc() + margin
    }
}

/// The access token's lifetime as the provider states it, within sane bounds.
fn lifetime(tokens: &TokenResponse) -> Duration {
    tokens
        .expires_in
        .map(Duration::from_secs)
        .unwrap_or(DEFAULT_LIFETIME)
        .clamp(MIN_LIFETIME, MAX_LIFETIME)
}

struct Session {
    provider: Provider,
    record: SessionRecord,
    access_token: Option<String>,
    expires: Expiry,
}

pub struct Auth {
    http: reqwest::Client,
    config_dir: PathBuf,
    origin: Option<String>,
    vault: Vault,
    browser: Browser,
    session: Mutex<Option<Session>>,
    pending: StdMutex<Option<oneshot::Sender<()>>>,
    /// Raised by every sign-in and sign-out. A sign-in keeps its tokens only if no other
    /// sign-in or sign-out started while it waited for the browser or the provider.
    generation: AtomicU64,
}

fn sign_in_error(error: OidcError) -> CommandError {
    match error {
        OidcError::NotOidc => CommandError::new(
            "not_oidc",
            "This server uses the development sign-in, not an identity provider.",
        ),
        OidcError::ServerUnreachable(_) => CommandError::new(
            "server_unreachable",
            "The server could not be reached. Check the connection and try again.",
        ),
        OidcError::ProviderUnreachable(_) => CommandError::new(
            "provider_error",
            "The sign-in provider could not be reached. Check the connection and try again.",
        ),
        OidcError::Provider(detail) | OidcError::Refused(detail) => {
            log::warn!("sign-in failed at the provider: {detail}");
            CommandError::new(
                "provider_error",
                "The sign-in provider did not complete the sign-in. Try again, or ask your administrator.",
            )
        }
    }
}

fn callback_error(error: CallbackError) -> CommandError {
    match error {
        CallbackError::TimedOut => CommandError::new(
            "timed_out",
            "Sign-in took longer than five minutes. Start it again.",
        ),
        CallbackError::Cancelled => CommandError::new("cancelled", "Sign-in was cancelled."),
        CallbackError::Provider(error) if error == "access_denied" => {
            CommandError::new("cancelled", "Sign-in was cancelled in the browser.")
        }
        CallbackError::Provider(error) => {
            log::warn!("the provider ended the sign-in with {error}");
            CommandError::new(
                "provider_error",
                "The sign-in provider did not complete the sign-in. Try again, or ask your administrator.",
            )
        }
        CallbackError::Listener(detail) => {
            log::error!("sign-in could not listen for the browser: {detail}");
            CommandError::new(
                "sign_in_failed",
                "Sign-in could not start on this computer.",
            )
        }
    }
}

fn cancelled() -> CommandError {
    CommandError::new("cancelled", "Sign-in was cancelled.")
}

fn provider_unreachable() -> CommandError {
    CommandError::new(
        "provider_unreachable",
        "The sign-in provider could not be reached or did not answer. Check the connection and try again.",
    )
}

fn store_unavailable(error: &StoreError) -> CommandError {
    log::warn!("the stored session could not be read now: {error}");
    CommandError::new(
        "credential_store_unavailable",
        "The system's credential store could not be opened. Unlock it and try again, or sign out and sign in again.",
    )
}

impl Auth {
    pub fn new(
        http: reqwest::Client,
        config_dir: PathBuf,
        origin: Option<String>,
        vault: Vault,
        browser: Browser,
    ) -> Self {
        Self {
            http,
            config_dir,
            origin,
            vault,
            browser,
            session: Mutex::new(None),
            pending: StdMutex::new(None),
            generation: AtomicU64::new(0),
        }
    }

    pub fn vault(&self) -> &Vault {
        &self.vault
    }

    fn session_file(&self) -> PathBuf {
        self.config_dir.join(SESSION_FILE)
    }

    fn read_record(&self) -> Option<SessionRecord> {
        let text = fs::read_to_string(self.session_file()).ok()?;
        serde_json::from_str(&text).ok()
    }

    fn write_record(&self, record: &SessionRecord) {
        let written = fs::create_dir_all(&self.config_dir).and_then(|()| {
            fs::write(
                self.session_file(),
                serde_json::to_string_pretty(record).unwrap_or_default(),
            )
        });
        if let Err(error) = written {
            log::warn!("the session could not be recorded: {error}");
        }
    }

    fn forget_record(&self) {
        let _ = fs::remove_file(self.session_file());
    }

    fn origin(&self) -> CommandResult<&str> {
        self.origin
            .as_deref()
            .ok_or_else(|| CommandError::new("no_server", "Connect to a server first."))
    }

    /// Whether a session is held now (for diagnostics; no network).
    pub async fn signed_in(&self) -> bool {
        self.session.lock().await.is_some() || self.read_record().is_some()
    }

    /// Signs in through the system browser. An earlier sign-in that has not finished is
    /// cancelled and keeps nothing. `again` asks the provider not to answer with a session the
    /// browser still has.
    pub async fn sign_in(&self, again: bool) -> CommandResult<SignedIn> {
        let origin = self.origin()?.to_owned();
        let generation = self.generation.fetch_add(1, Ordering::SeqCst) + 1;
        let (cancel_sender, cancel) = oneshot::channel();
        if let Some(previous) = self
            .pending
            .lock()
            .expect("pending sign-in lock")
            .replace(cancel_sender)
        {
            let _ = previous.send(());
        }

        let provider = oidc::resolve(&self.http, &origin)
            .await
            .map_err(sign_in_error)?;
        let loopback = Loopback::bind().await.map_err(callback_error)?;
        let redirect_uri = loopback.redirect_uri().to_owned();
        let pkce = Pkce::generate();
        let state = oidc::random_token(32);
        let url = oidc::authorization_url(&provider, &redirect_uri, &state, &pkce.challenge, again)
            .map_err(sign_in_error)?;
        (self.browser)(url.as_str()).map_err(|error| {
            log::error!("the browser could not be opened: {error}");
            CommandError::new(
                "sign_in_failed",
                "The app could not open your web browser to sign in.",
            )
        })?;

        let code = loopback
            .wait_for_code(&state, SIGN_IN_TIMEOUT, cancel)
            .await
            .map_err(callback_error)?;
        let tokens =
            oidc::exchange_code(&self.http, &provider, &code, &redirect_uri, &pkce.verifier)
                .await
                .map_err(sign_in_error)?;

        // Kept only if no sign-out or newer sign-in started meanwhile. Checked and committed
        // under the session lock, which a sign-out also takes.
        let mut guard = self.session.lock().await;
        if self.generation.load(Ordering::SeqCst) != generation {
            drop(guard);
            log::info!("a sign-out or another sign-in came first; this sign-in is dropped");
            if let Some(refresh_token) = &tokens.refresh_token {
                oidc::revoke(&self.http, &provider, refresh_token).await;
            }
            return Err(cancelled());
        }

        let record = SessionRecord {
            origin,
            issuer: provider.sign_in.issuer.clone(),
            client_id: provider.client_id().to_owned(),
        };
        let previous = guard
            .take()
            .map(|session| session.record)
            .or_else(|| self.read_record());
        if let Some(previous) = previous
            && previous.account() != record.account()
        {
            self.delete_stored_token(&previous).await;
        }
        let persisted = match &tokens.refresh_token {
            Some(refresh_token) => {
                let vault = self.vault.clone();
                let account = record.account();
                let secret = refresh_token.clone();
                tokio::task::spawn_blocking(move || vault.put(&account, &secret))
                    .await
                    .unwrap_or(false)
            }
            None => false,
        };
        // The record finds the stored token after a restart; a session kept only in memory
        // has nothing to find.
        if persisted {
            self.write_record(&record);
        } else {
            self.forget_record();
        }
        let expires = Expiry::after(lifetime(&tokens));
        *guard = Some(Session {
            provider,
            record,
            access_token: Some(tokens.access_token),
            expires,
        });
        log::info!("signed in (session saved: {persisted})");
        Ok(SignedIn {
            expires_at: expires.wall.format(&Rfc3339).unwrap_or_default(),
            persisted,
        })
    }

    async fn stored_refresh_token(&self, account: String) -> Result<Option<String>, StoreError> {
        let vault = self.vault.clone();
        tokio::task::spawn_blocking(move || vault.get(&account))
            .await
            .unwrap_or_else(|error| Err(StoreError::Unavailable(error.to_string())))
    }

    async fn delete_stored_token(&self, record: &SessionRecord) {
        let vault = self.vault.clone();
        let account = record.account();
        let _ = tokio::task::spawn_blocking(move || vault.delete(&account)).await;
    }

    async fn drop_stored(&self, record: &SessionRecord) {
        self.delete_stored_token(record).await;
        self.forget_record();
    }

    /// A valid access token: the current one, or one refreshed with the stored refresh token.
    /// None when signed out or the provider refused the refresh token for good. A provider or
    /// credential store that cannot answer now is an error, and the session is kept.
    pub async fn access_token(&self) -> CommandResult<Option<String>> {
        let mut guard = self.session.lock().await;
        if guard.is_none() {
            let Some(record) = self.read_record() else {
                return Ok(None);
            };
            let Ok(origin) = self.origin() else {
                return Ok(None);
            };
            if record.origin != origin {
                self.drop_stored(&record).await;
                return Ok(None);
            }
            let provider = match oidc::resolve(&self.http, origin).await {
                Ok(provider) => provider,
                Err(OidcError::NotOidc) => {
                    self.drop_stored(&record).await;
                    return Ok(None);
                }
                Err(error) => {
                    log::warn!("the session could not be restored now: {error}");
                    return Err(provider_unreachable());
                }
            };
            if !record.issued_by(&provider) {
                // The server now signs in elsewhere; the old session cannot be used.
                self.drop_stored(&record).await;
                return Ok(None);
            }
            *guard = Some(Session {
                provider,
                record,
                access_token: None,
                expires: Expiry::after(Duration::ZERO),
            });
        }
        let (provider, account) = {
            let session = guard.as_ref().expect("a session was just ensured");
            if let Some(token) = &session.access_token
                && session.expires.fresh(REFRESH_MARGIN)
            {
                return Ok(Some(token.clone()));
            }
            (session.provider.clone(), session.record.account())
        };

        let refresh_token = match self.stored_refresh_token(account.clone()).await {
            Ok(Some(refresh_token)) => refresh_token,
            Ok(None) => {
                log::info!("the access token expired and there is no refresh token");
                if let Some(session) = guard.take() {
                    self.drop_stored(&session.record).await;
                }
                return Ok(None);
            }
            // Locked or refused for now: keep everything and let the person try again.
            Err(error) => return Err(store_unavailable(&error)),
        };
        match oidc::refresh(&self.http, &provider, &refresh_token).await {
            Ok(tokens) => {
                if let Some(rotated) = tokens.refresh_token.clone() {
                    let vault = self.vault.clone();
                    let _ =
                        tokio::task::spawn_blocking(move || vault.put(&account, &rotated)).await;
                }
                if let Some(session) = guard.as_mut() {
                    session.access_token = Some(tokens.access_token.clone());
                    session.expires = Expiry::after(lifetime(&tokens));
                }
                Ok(Some(tokens.access_token))
            }
            Err(OidcError::Refused(reason)) => {
                log::info!("the provider refused the refresh ({reason}); signing out");
                if let Some(session) = guard.take() {
                    self.drop_stored(&session.record).await;
                }
                Ok(None)
            }
            Err(error) => {
                log::warn!("the access token could not be refreshed now: {error}");
                Err(provider_unreachable())
            }
        }
    }

    /// Forgets the session here, and revokes the refresh token at the provider that issued it
    /// when that provider allows. A sign-in still waiting for the browser or the provider is
    /// cancelled and keeps nothing.
    pub async fn sign_out(&self) {
        self.generation.fetch_add(1, Ordering::SeqCst);
        if let Some(pending) = self.pending.lock().expect("pending sign-in lock").take() {
            let _ = pending.send(());
        }
        // Everything local happens under the session lock, so no token request or sign-in can
        // bring the session back half-way through.
        let (record, provider, refresh_token) = {
            let mut guard = self.session.lock().await;
            let (record, provider) = match guard.take() {
                Some(session) => (Some(session.record), Some(session.provider)),
                None => (self.read_record(), None),
            };
            let Some(record) = record else {
                log::info!("signed out");
                return;
            };
            let refresh_token = match self.stored_refresh_token(record.account()).await {
                Ok(refresh_token) => refresh_token,
                Err(error) => {
                    log::warn!(
                        "the stored session could not be read, so it is not revoked: {error}"
                    );
                    None
                }
            };
            self.drop_stored(&record).await;
            (record, provider, refresh_token)
        };
        if let Some(refresh_token) = refresh_token {
            let provider = match provider {
                Some(provider) => Some(provider),
                // Only to revoke; the local session is already gone, so do not wait long. The
                // server may name another provider or client by now: the token goes only to the
                // one that issued it.
                None => {
                    tokio::time::timeout(SIGN_OUT_LOOKUP, oidc::resolve(&self.http, &record.origin))
                        .await
                        .ok()
                        .and_then(Result::ok)
                        .filter(|provider| record.issued_by(provider))
                }
            };
            match provider {
                Some(provider) => oidc::revoke(&self.http, &provider, &refresh_token).await,
                None => log::info!(
                    "the issuing provider is not known now; the token is only deleted here"
                ),
            }
        }
        log::info!("signed out");
    }
}

#[cfg(test)]
mod tests;
