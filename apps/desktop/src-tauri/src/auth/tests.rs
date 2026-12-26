//! The desktop sign-in against a fake server and OpenID provider on this computer. The
//! "browser" follows the authorization redirect back to the loopback listener, as a real one
//! would after the person signs in.

use std::collections::HashMap;
use std::path::Path;
use std::sync::{Arc, Mutex as StdMutex};

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;
use url::Url;

use super::vault::testing::{BrokenStore, FlakyStore, mock_store};
use super::vault::{SecretStore, Vault};
use super::*;

#[derive(Default)]
struct FakeState {
    development: bool,
    /// The issuer the server's meta names, when not this fake itself.
    issuer: Option<String>,
    deny: bool,
    refuse_refresh: bool,
    /// A whole HTTP answer the token endpoint gives to refresh requests.
    refresh_failure: Option<String>,
    /// Gives the first token a lifetime no clock can add.
    huge_lifetime: bool,
    /// Holds token answers back, to act while a sign-in exchanges its code.
    token_delay: Option<std::time::Duration>,
    token_started: usize,
    challenge: Option<String>,
    redirect_uri: Option<String>,
    valid_refresh: Vec<String>,
    issued: usize,
    revoked: Vec<String>,
    token_requests: Vec<HashMap<String, String>>,
}

struct Fake {
    origin: String,
    state: Arc<StdMutex<FakeState>>,
}

struct Request {
    method: String,
    url: Url,
    form: HashMap<String, String>,
}

async fn read_request(stream: &mut tokio::net::TcpStream, base: &str) -> Option<Request> {
    let mut buffer = Vec::new();
    let mut chunk = [0_u8; 4096];
    let head_end = loop {
        let read = stream.read(&mut chunk).await.ok()?;
        if read == 0 {
            return None;
        }
        buffer.extend_from_slice(&chunk[..read]);
        if let Some(position) = buffer.windows(4).position(|window| window == b"\r\n\r\n") {
            break position + 4;
        }
    };
    let head = String::from_utf8_lossy(&buffer[..head_end]).to_string();
    let length = head
        .lines()
        .find_map(|line| {
            let (name, value) = line.split_once(':')?;
            name.eq_ignore_ascii_case("content-length")
                .then(|| value.trim().parse::<usize>().ok())?
        })
        .unwrap_or(0);
    while buffer.len() < head_end + length {
        let read = stream.read(&mut chunk).await.ok()?;
        if read == 0 {
            break;
        }
        buffer.extend_from_slice(&chunk[..read]);
    }
    let mut first = head.lines().next()?.split(' ');
    let method = first.next()?.to_owned();
    let target = first.next()?.to_owned();
    let body = &buffer[head_end..];
    Some(Request {
        method,
        url: Url::parse(&format!("{base}{target}")).ok()?,
        form: url::form_urlencoded::parse(body).into_owned().collect(),
    })
}

fn reply(status: &str, headers: &[(&str, &str)], body: &str) -> String {
    let mut text = format!(
        "HTTP/1.1 {status}\r\nContent-Length: {}\r\nConnection: close\r\n",
        body.len()
    );
    for (name, value) in headers {
        text.push_str(&format!("{name}: {value}\r\n"));
    }
    text.push_str("\r\n");
    text.push_str(body);
    text
}

fn json(body: serde_json::Value) -> String {
    reply(
        "200 OK",
        &[("Content-Type", "application/json")],
        &body.to_string(),
    )
}

fn refused() -> String {
    reply(
        "400 Bad Request",
        &[("Content-Type", "application/json")],
        r#"{"error":"invalid_grant"}"#,
    )
}

fn answer(request: &Request, base: &str, state: &StdMutex<FakeState>) -> String {
    let mut fake = state.lock().unwrap();
    match (request.method.as_str(), request.url.path()) {
        ("GET", "/api/v1/meta") if fake.development => {
            json(serde_json::json!({"api_version": "1", "sign_in": {"mode": "dev"}}))
        }
        ("GET", "/api/v1/meta") => json(serde_json::json!({
            "api_version": "1",
            "sign_in": {
                "mode": "oidc",
                "issuer": fake.issuer.as_deref().unwrap_or(base),
                "web_client_id": "research-web",
                "desktop_client_id": "research-desktop",
                "scopes": ["openid", "offline_access"],
                "audience": null
            }
        })),
        ("GET", "/.well-known/openid-configuration") => json(serde_json::json!({
            "issuer": base,
            "authorization_endpoint": format!("{base}/authorize"),
            "token_endpoint": format!("{base}/token"),
            "revocation_endpoint": format!("{base}/revoke"),
        })),
        ("GET", "/authorize") => {
            let query: HashMap<_, _> = request.url.query_pairs().into_owned().collect();
            fake.challenge = query.get("code_challenge").cloned();
            fake.redirect_uri = query.get("redirect_uri").cloned();
            let outcome = if fake.deny {
                "error=access_denied".to_owned()
            } else {
                "code=the-code".to_owned()
            };
            let location = format!(
                "{}?{outcome}&state={}",
                query["redirect_uri"], query["state"]
            );
            reply("302 Found", &[("Location", &location)], "")
        }
        ("POST", "/token") => {
            fake.token_requests.push(request.form.clone());
            let form = &request.form;
            if form.get("client_id").map(String::as_str) != Some("research-desktop") {
                return refused();
            }
            match form.get("grant_type").map(String::as_str) {
                Some("authorization_code") => {
                    let verified = form.get("code").map(String::as_str) == Some("the-code")
                        && form.get("redirect_uri") == fake.redirect_uri.as_ref()
                        && form
                            .get("code_verifier")
                            .map(|verifier| oidc::s256(verifier))
                            == fake.challenge;
                    if !verified {
                        return refused();
                    }
                    fake.issued += 1;
                    fake.valid_refresh.push("refresh-1".into());
                    // Short-lived on purpose: the next request for a token refreshes it.
                    let expires_in = if fake.huge_lifetime { u64::MAX } else { 30 };
                    json(serde_json::json!({
                        "access_token": "access-1", "token_type": "Bearer",
                        "expires_in": expires_in, "refresh_token": "refresh-1"
                    }))
                }
                Some("refresh_token") => {
                    if let Some(failure) = &fake.refresh_failure {
                        return failure.clone();
                    }
                    let presented = form.get("refresh_token").cloned().unwrap_or_default();
                    if fake.refuse_refresh || !fake.valid_refresh.contains(&presented) {
                        return refused();
                    }
                    fake.valid_refresh.retain(|token| token != &presented);
                    fake.issued += 1;
                    let next = fake.issued;
                    fake.valid_refresh.push(format!("refresh-{next}"));
                    json(serde_json::json!({
                        "access_token": format!("access-{next}"), "token_type": "bearer",
                        "expires_in": 3600, "refresh_token": format!("refresh-{next}")
                    }))
                }
                _ => refused(),
            }
        }
        ("POST", "/revoke") => {
            if let Some(token) = request.form.get("token") {
                fake.revoked.push(token.clone());
            }
            reply("200 OK", &[], "")
        }
        _ => reply("404 Not Found", &[], ""),
    }
}

impl Fake {
    async fn start() -> Self {
        let listener = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
        let origin = format!("http://127.0.0.1:{}", listener.local_addr().unwrap().port());
        let state = Arc::new(StdMutex::new(FakeState::default()));
        let shared = state.clone();
        let base = origin.clone();
        tokio::spawn(async move {
            loop {
                let Ok((mut stream, _)) = listener.accept().await else {
                    continue;
                };
                let state = shared.clone();
                let base = base.clone();
                tokio::spawn(async move {
                    if let Some(request) = read_request(&mut stream, &base).await {
                        if request.url.path() == "/token" {
                            let delay = {
                                let mut fake = state.lock().unwrap();
                                fake.token_started += 1;
                                fake.token_delay
                            };
                            if let Some(delay) = delay {
                                tokio::time::sleep(delay).await;
                            }
                        }
                        let response = answer(&request, &base, &state);
                        let _ = stream.write_all(response.as_bytes()).await;
                    }
                    let _ = stream.shutdown().await;
                });
            }
        });
        Self { origin, state }
    }

    fn set(&self, change: impl FnOnce(&mut FakeState)) {
        change(&mut self.state.lock().unwrap());
    }

    fn read<T>(&self, read: impl FnOnce(&FakeState) -> T) -> T {
        read(&self.state.lock().unwrap())
    }
}

/// A browser that signs in at once: it follows the provider's redirect to the loopback.
fn following_browser() -> Browser {
    Arc::new(|url: &str| {
        let url = url.to_owned();
        tokio::spawn(async move {
            let http = crate::http::client();
            let response = http.get(&url).send().await.unwrap();
            let location = response.headers()["location"].to_str().unwrap().to_owned();
            let _ = http.get(location).send().await;
        });
        Ok(())
    })
}

/// A browser the person never finishes signing in with.
fn idle_browser() -> Browser {
    Arc::new(|_: &str| Ok(()))
}

/// A browser that only remembers the authorization URL it was given.
fn capturing_browser() -> (Browser, Arc<StdMutex<Option<String>>>) {
    let opened = Arc::new(StdMutex::new(None));
    let seen = opened.clone();
    let browser: Browser = Arc::new(move |url: &str| {
        *seen.lock().unwrap() = Some(url.to_owned());
        Ok(())
    });
    (browser, opened)
}

/// Waits (at most 5 s) until `ready` holds.
async fn until(mut ready: impl FnMut() -> bool) {
    let deadline = Instant::now() + Duration::from_secs(5);
    while !ready() && Instant::now() < deadline {
        tokio::time::sleep(Duration::from_millis(10)).await;
    }
    assert!(ready(), "the condition did not hold within 5 s");
}

fn temp_dir(name: &str) -> PathBuf {
    let dir = std::env::temp_dir().join(format!(
        "research-desktop-auth-{name}-{}",
        std::process::id()
    ));
    let _ = fs::remove_dir_all(&dir);
    dir
}

fn auth(fake: &Fake, dir: &Path, store: Arc<dyn SecretStore>, browser: Browser) -> Auth {
    Auth::new(
        crate::http::client(),
        dir.to_path_buf(),
        Some(fake.origin.clone()),
        Vault::new(store),
        browser,
    )
}

fn account(fake: &Fake) -> String {
    format!("{0}|{0}|research-desktop", fake.origin)
}

#[tokio::test(flavor = "multi_thread")]
async fn signing_in_refreshing_and_signing_out() {
    let fake = Fake::start().await;
    let dir = temp_dir("full");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    let auth = auth(&fake, &dir, store.clone(), following_browser());

    let signed_in = auth.sign_in(false).await.unwrap();

    assert!(signed_in.persisted);
    assert!(OffsetDateTime::parse(&signed_in.expires_at, &Rfc3339).is_ok());
    assert_eq!(store.get(&account(&fake)), Ok(Some("refresh-1".into())));
    assert!(auth.signed_in().await);
    let exchange = fake.read(|state| state.token_requests[0].clone());
    assert_eq!(exchange["grant_type"], "authorization_code");
    assert_eq!(exchange["code_verifier"].len(), 43);

    // The first token expires within the refresh margin, so it is refreshed and rotated.
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    assert_eq!(store.get(&account(&fake)), Ok(Some("refresh-2".into())));
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    assert_eq!(fake.read(|state| state.token_requests.len()), 2);

    auth.sign_out().await;

    assert_eq!(fake.read(|state| state.revoked.clone()), ["refresh-2"]);
    assert_eq!(store.get(&account(&fake)), Ok(None));
    assert!(!dir.join(SESSION_FILE).exists());
    assert_eq!(auth.access_token().await.unwrap(), None);
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_session_is_restored_after_a_restart() {
    let fake = Fake::start().await;
    let dir = temp_dir("restore");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    auth(&fake, &dir, store.clone(), following_browser())
        .sign_in(false)
        .await
        .unwrap();

    let restarted = auth(&fake, &dir, store.clone(), idle_browser());

    assert_eq!(
        restarted.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_refused_refresh_signs_out() {
    let fake = Fake::start().await;
    let dir = temp_dir("refused");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    let auth = auth(&fake, &dir, store.clone(), following_browser());
    auth.sign_in(false).await.unwrap();
    fake.set(|state| state.refuse_refresh = true);

    assert_eq!(auth.access_token().await.unwrap(), None);
    assert_eq!(store.get(&account(&fake)), Ok(None));
    assert!(!dir.join(SESSION_FILE).exists());
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn stray_callbacks_neither_end_nor_answer_a_sign_in() {
    let fake = Fake::start().await;
    let dir = temp_dir("stray");
    let (browser, opened) = capturing_browser();
    let auth = Arc::new(auth(&fake, &dir, Arc::new(mock_store()), browser));
    let waiting = tokio::spawn({
        let auth = auth.clone();
        async move { auth.sign_in(false).await }
    });
    until(|| opened.lock().unwrap().is_some()).await;
    let authorize = opened.lock().unwrap().clone().unwrap();
    let redirect_uri = Url::parse(&authorize)
        .unwrap()
        .query_pairs()
        .find(|(name, _)| name == "redirect_uri")
        .unwrap()
        .1
        .into_owned();
    let http = crate::http::client();

    // Another program on this computer tries to end the sign-in or to plant its own code.
    for stray in [
        "?error=access_denied",
        "?error=access_denied&state=forged",
        "?code=planted&state=forged",
        "?code=planted",
    ] {
        let answer = http
            .get(format!("{redirect_uri}{stray}"))
            .send()
            .await
            .unwrap();
        assert_eq!(answer.status().as_u16(), 400, "{stray}");
    }
    tokio::time::sleep(Duration::from_millis(100)).await;
    assert!(!waiting.is_finished());

    // The person finishes signing in.
    let location = http.get(&authorize).send().await.unwrap().headers()["location"]
        .to_str()
        .unwrap()
        .to_owned();
    http.get(location).send().await.unwrap();

    assert!(waiting.await.unwrap().is_ok());
    let requests = fake.read(|state| state.token_requests.clone());
    assert_eq!(requests.len(), 1);
    assert_eq!(requests[0]["code"], "the-code");
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn declining_in_the_browser_cancels() {
    let fake = Fake::start().await;
    fake.set(|state| state.deny = true);
    let dir = temp_dir("deny");
    let auth = auth(&fake, &dir, Arc::new(mock_store()), following_browser());

    assert_eq!(auth.sign_in(false).await.unwrap_err().code, "cancelled");
}

#[tokio::test(flavor = "multi_thread")]
async fn signing_out_cancels_a_sign_in_waiting_for_the_browser() {
    let fake = Fake::start().await;
    let dir = temp_dir("cancel");
    let auth = Arc::new(auth(&fake, &dir, Arc::new(mock_store()), idle_browser()));
    let waiting = tokio::spawn({
        let auth = auth.clone();
        async move { auth.sign_in(false).await }
    });
    // The sign-in registers itself as pending before anything else.
    until(|| auth.pending.lock().unwrap().is_some()).await;
    tokio::time::sleep(Duration::from_millis(100)).await;

    auth.sign_out().await;

    assert_eq!(waiting.await.unwrap().unwrap_err().code, "cancelled");
}

#[tokio::test(flavor = "multi_thread")]
async fn without_a_credential_store_the_session_lasts_until_the_app_closes() {
    let fake = Fake::start().await;
    let dir = temp_dir("broken");
    let auth = auth(&fake, &dir, Arc::new(BrokenStore), following_browser());

    let signed_in = auth.sign_in(false).await.unwrap();

    assert!(!signed_in.persisted);
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    // Nothing on disk points at a stored token, so the next start is simply signed out.
    assert!(!dir.join(SESSION_FILE).exists());
    let restarted = super::tests::auth(&fake, &dir, Arc::new(BrokenStore), idle_browser());
    assert_eq!(restarted.access_token().await.unwrap(), None);
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_development_server_or_no_server_has_no_provider_sign_in() {
    let fake = Fake::start().await;
    fake.set(|state| state.development = true);
    let dir = temp_dir("dev");
    let auth = auth(&fake, &dir, Arc::new(mock_store()), following_browser());
    assert_eq!(auth.sign_in(false).await.unwrap_err().code, "not_oidc");

    let unconnected = Auth::new(
        crate::http::client(),
        dir,
        None,
        Vault::new(Arc::new(mock_store())),
        following_browser(),
    );
    assert_eq!(
        unconnected.sign_in(false).await.unwrap_err().code,
        "no_server"
    );
    assert_eq!(unconnected.access_token().await.unwrap(), None);
}

#[tokio::test(flavor = "multi_thread")]
async fn an_unreachable_server_is_reported_as_such() {
    let dir = temp_dir("unreachable");
    // A port nothing listens on.
    let closed = TcpListener::bind(("127.0.0.1", 0)).await.unwrap();
    let origin = format!("http://127.0.0.1:{}", closed.local_addr().unwrap().port());
    drop(closed);
    let auth = Auth::new(
        crate::http::client(),
        dir,
        Some(origin),
        Vault::new(Arc::new(mock_store())),
        following_browser(),
    );

    assert_eq!(
        auth.sign_in(false).await.unwrap_err().code,
        "server_unreachable"
    );
}

#[tokio::test(flavor = "multi_thread")]
async fn signing_out_after_a_restart_revokes_only_at_the_issuing_provider() {
    let fake = Fake::start().await;
    let other = Fake::start().await;
    let dir = temp_dir("revoke-issuer");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    auth(&fake, &dir, store.clone(), following_browser())
        .sign_in(false)
        .await
        .unwrap();

    // After a restart the server names another provider; the stored token is not sent there.
    fake.set(|state| state.issuer = Some(other.origin.clone()));
    let restarted = auth(&fake, &dir, store.clone(), idle_browser());
    restarted.sign_out().await;

    assert!(other.read(|state| state.revoked.is_empty()));
    assert!(fake.read(|state| state.revoked.is_empty()));
    assert_eq!(store.get(&account(&fake)), Ok(None));
    assert!(!dir.join(SESSION_FILE).exists());

    // With the same provider it is revoked there.
    fake.set(|state| state.issuer = None);
    auth(&fake, &dir, store.clone(), following_browser())
        .sign_in(false)
        .await
        .unwrap();
    auth(&fake, &dir, store.clone(), idle_browser())
        .sign_out()
        .await;
    assert_eq!(fake.read(|state| state.revoked.clone()), ["refresh-1"]);
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_token_past_its_time_on_either_clock_is_refreshed() {
    let fake = Fake::start().await;
    let dir = temp_dir("clocks");
    let auth = auth(&fake, &dir, Arc::new(mock_store()), following_browser());
    auth.sign_in(false).await.unwrap();
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );

    // The computer slept past the expiry: the monotonic clock stood still, the wall clock not.
    if let Some(session) = auth.session.lock().await.as_mut() {
        session.expires.wall = OffsetDateTime::now_utc() - Duration::from_secs(1);
    }
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-3")
    );

    // The wall clock was set back: the monotonic clock still counts.
    if let Some(session) = auth.session.lock().await.as_mut() {
        session.expires.monotonic = Instant::now();
    }
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-4")
    );
    let _ = fs::remove_dir_all(dir);
}

#[test]
fn token_lifetimes_are_bounded_and_both_clocks_must_agree() {
    let tokens = |expires_in| TokenResponse {
        access_token: "a".into(),
        token_type: None,
        expires_in,
        refresh_token: None,
    };
    assert_eq!(lifetime(&tokens(Some(u64::MAX))), MAX_LIFETIME);
    assert_eq!(lifetime(&tokens(Some(0))), MIN_LIFETIME);
    assert_eq!(lifetime(&tokens(None)), DEFAULT_LIFETIME);
    assert_eq!(lifetime(&tokens(Some(3600))), Duration::from_secs(3600));
    // The longest lifetime still fits both clocks.
    assert!(Expiry::after(lifetime(&tokens(Some(u64::MAX)))).fresh(REFRESH_MARGIN));

    let hour = Duration::from_secs(3600);
    let fresh = Expiry::after(hour);
    assert!(fresh.fresh(REFRESH_MARGIN));
    let slept = Expiry {
        wall: OffsetDateTime::now_utc() - Duration::from_secs(1),
        ..fresh
    };
    assert!(!slept.fresh(REFRESH_MARGIN));
    let clock_set_back = Expiry {
        monotonic: Instant::now(),
        ..fresh
    };
    assert!(!clock_set_back.fresh(REFRESH_MARGIN));
}

#[tokio::test(flavor = "multi_thread")]
async fn a_huge_token_lifetime_is_capped() {
    let fake = Fake::start().await;
    fake.set(|state| state.huge_lifetime = true);
    let dir = temp_dir("huge");
    let auth = auth(&fake, &dir, Arc::new(mock_store()), following_browser());

    let signed_in = auth.sign_in(false).await.unwrap();

    let expires_at = OffsetDateTime::parse(&signed_in.expires_at, &Rfc3339).unwrap();
    let latest = OffsetDateTime::now_utc() + MAX_LIFETIME;
    assert!(expires_at <= latest && expires_at > latest - Duration::from_secs(60));
    // Fresh for a day, so it is handed out without a refresh.
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-1")
    );
    assert_eq!(fake.read(|state| state.token_requests.len()), 1);
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_credential_store_that_cannot_be_read_now_keeps_the_session() {
    let fake = Fake::start().await;
    let dir = temp_dir("locked");
    let store = Arc::new(FlakyStore::working());
    let auth = auth(&fake, &dir, store.clone(), following_browser());
    auth.sign_in(false).await.unwrap();

    // The keychain is locked when the short first token needs refreshing.
    store.fail(true);
    let error = auth.access_token().await.unwrap_err();
    assert_eq!(error.code, "credential_store_unavailable");
    assert!(dir.join(SESSION_FILE).exists());
    assert!(auth.signed_in().await);
    store.fail(false);
    assert_eq!(store.get(&account(&fake)), Ok(Some("refresh-1".into())));
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );

    // The same after a restart: nothing is deleted while the store is locked.
    let restarted = super::tests::auth(&fake, &dir, store.clone(), idle_browser());
    store.fail(true);
    assert_eq!(
        restarted.access_token().await.unwrap_err().code,
        "credential_store_unavailable"
    );
    store.fail(false);
    assert!(dir.join(SESSION_FILE).exists());
    assert_eq!(
        restarted.access_token().await.unwrap().as_deref(),
        Some("access-3")
    );
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn a_busy_or_failing_provider_keeps_the_session() {
    let fake = Fake::start().await;
    let dir = temp_dir("busy");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    let auth = auth(&fake, &dir, store.clone(), following_browser());
    auth.sign_in(false).await.unwrap();

    for failure in [
        reply(
            "429 Too Many Requests",
            &[("Content-Type", "application/json"), ("Retry-After", "5")],
            r#"{"error":"slow_down"}"#,
        ),
        reply("503 Service Unavailable", &[], ""),
        reply("408 Request Timeout", &[], ""),
        reply(
            "401 Unauthorized",
            &[("Content-Type", "text/html")],
            "<html><body>Sign in to the proxy</body></html>",
        ),
        reply(
            "400 Bad Request",
            &[("Content-Type", "application/json")],
            r#"{"error":"invalid_request"}"#,
        ),
    ] {
        let status = failure.lines().next().unwrap().to_owned();
        fake.set(|state| state.refresh_failure = Some(failure));
        let error = auth.access_token().await.unwrap_err();
        assert_eq!(error.code, "provider_unreachable", "{status}");
        assert!(auth.signed_in().await, "{status}");
        assert_eq!(store.get(&account(&fake)), Ok(Some("refresh-1".into())));
    }

    fake.set(|state| state.refresh_failure = None);
    assert_eq!(
        auth.access_token().await.unwrap().as_deref(),
        Some("access-2")
    );
    let _ = fs::remove_dir_all(dir);
}

#[tokio::test(flavor = "multi_thread")]
async fn signing_out_during_the_code_exchange_keeps_nothing() {
    let fake = Fake::start().await;
    fake.set(|state| state.token_delay = Some(Duration::from_millis(500)));
    let dir = temp_dir("exchange");
    let store: Arc<dyn SecretStore> = Arc::new(mock_store());
    let auth = Arc::new(auth(&fake, &dir, store.clone(), following_browser()));
    let signing_in = tokio::spawn({
        let auth = auth.clone();
        async move { auth.sign_in(false).await }
    });
    until(|| fake.read(|state| state.token_started) == 1).await;

    auth.sign_out().await;

    assert_eq!(signing_in.await.unwrap().unwrap_err().code, "cancelled");
    assert_eq!(store.get(&account(&fake)), Ok(None));
    assert!(!dir.join(SESSION_FILE).exists());
    assert!(!auth.signed_in().await);
    assert_eq!(auth.access_token().await.unwrap(), None);
    // The tokens it was given are handed back.
    assert_eq!(fake.read(|state| state.revoked.clone()), ["refresh-1"]);
    let _ = fs::remove_dir_all(dir);
}
