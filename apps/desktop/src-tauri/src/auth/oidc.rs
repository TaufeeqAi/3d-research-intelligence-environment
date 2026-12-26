//! OpenID Connect pieces of the desktop sign-in: the server's sign-in method, the provider's
//! discovery document, PKCE, the authorization URL and the token endpoint (RFC 6749, 7636, 8252).

use base64::Engine;
use base64::engine::general_purpose::URL_SAFE_NO_PAD;
use serde::Deserialize;
use sha2::{Digest, Sha256};
use url::Url;

use crate::server::is_loopback_host;

/// The part of `GET /api/v1/meta` the desktop sign-in needs.
#[derive(Debug, Clone, Deserialize)]
pub struct ServerMeta {
    pub sign_in: SignInMethod,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "mode", rename_all = "lowercase")]
pub enum SignInMethod {
    Dev,
    Oidc(OidcSignIn),
}

#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct OidcSignIn {
    pub issuer: String,
    pub desktop_client_id: String,
    pub scopes: Vec<String>,
    #[serde(default)]
    pub audience: Option<String>,
}

/// The fields of `<issuer>/.well-known/openid-configuration` the sign-in uses.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct ProviderMetadata {
    pub issuer: String,
    pub authorization_endpoint: String,
    pub token_endpoint: String,
    #[serde(default)]
    pub revocation_endpoint: Option<String>,
}

/// A provider the server named, with its endpoints checked.
#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Provider {
    pub sign_in: OidcSignIn,
    pub metadata: ProviderMetadata,
}

impl Provider {
    pub fn client_id(&self) -> &str {
        &self.sign_in.desktop_client_id
    }
}

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum OidcError {
    #[error("the server could not be reached: {0}")]
    ServerUnreachable(String),
    #[error("the server uses the development sign-in")]
    NotOidc,
    #[error("the sign-in provider could not be used: {0}")]
    Provider(String),
    #[error("the sign-in provider could not be reached: {0}")]
    ProviderUnreachable(String),
    #[error("the provider refused the request: {0}")]
    Refused(String),
}

fn trim_issuer(issuer: &str) -> &str {
    issuer.trim_end_matches('/')
}

/// An endpoint must be https, or plain http on this computer (a provider for local work).
fn checked_endpoint(name: &str, value: &str) -> Result<Url, OidcError> {
    let url = Url::parse(value)
        .map_err(|_| OidcError::Provider(format!("the {name} is not a valid URL")))?;
    let host = url
        .host()
        .ok_or_else(|| OidcError::Provider(format!("the {name} has no host")))?;
    match url.scheme() {
        "https" => Ok(url),
        "http" if is_loopback_host(&host) => Ok(url),
        _ => Err(OidcError::Provider(format!("the {name} must use https"))),
    }
}

/// Reads the sign-in method from the stored server, then the provider's discovery document.
/// The provider must name itself exactly as the server names it.
pub async fn resolve(http: &reqwest::Client, origin: &str) -> Result<Provider, OidcError> {
    let meta: ServerMeta = http
        .get(format!("{origin}/api/v1/meta"))
        .send()
        .await
        .map_err(|error| OidcError::ServerUnreachable(error.without_url().to_string()))?
        .error_for_status()
        .map_err(|error| OidcError::ServerUnreachable(error.without_url().to_string()))?
        .json()
        .await
        .map_err(|_| OidcError::ServerUnreachable("unexpected answer to /api/v1/meta".into()))?;
    let SignInMethod::Oidc(sign_in) = meta.sign_in else {
        return Err(OidcError::NotOidc);
    };
    if !sign_in.scopes.iter().any(|scope| scope == "openid") {
        return Err(OidcError::Provider(
            "the scopes do not include openid".into(),
        ));
    }
    let issuer = checked_endpoint("issuer", trim_issuer(&sign_in.issuer))?;
    let discovery = format!(
        "{}/.well-known/openid-configuration",
        trim_issuer(issuer.as_str())
    );
    let metadata: ProviderMetadata = http
        .get(discovery)
        .send()
        .await
        .map_err(|error| OidcError::ProviderUnreachable(error.without_url().to_string()))?
        .error_for_status()
        .map_err(|error| OidcError::Provider(error.without_url().to_string()))?
        .json()
        .await
        .map_err(|_| OidcError::Provider("unexpected discovery document".into()))?;
    if trim_issuer(&metadata.issuer) != trim_issuer(&sign_in.issuer) {
        return Err(OidcError::Provider(
            "the provider names a different issuer than the server".into(),
        ));
    }
    checked_endpoint("authorization endpoint", &metadata.authorization_endpoint)?;
    checked_endpoint("token endpoint", &metadata.token_endpoint)?;
    if let Some(revocation) = &metadata.revocation_endpoint {
        checked_endpoint("revocation endpoint", revocation)?;
    }
    Ok(Provider { sign_in, metadata })
}

/// Random URL-safe text from `bytes` random bytes.
pub fn random_token(bytes: usize) -> String {
    let mut buffer = vec![0_u8; bytes];
    getrandom::fill(&mut buffer).expect("the operating system provides random bytes");
    URL_SAFE_NO_PAD.encode(buffer)
}

/// A PKCE verifier and its S256 challenge.
#[derive(Debug, Clone)]
pub struct Pkce {
    pub verifier: String,
    pub challenge: String,
}

impl Pkce {
    /// A fresh verifier from the operating system's random source.
    pub fn generate() -> Self {
        // 32 bytes give a 43-character verifier, the shortest RFC 7636 allows.
        let verifier = random_token(32);
        let challenge = s256(&verifier);
        Self {
            verifier,
            challenge,
        }
    }
}

pub fn s256(verifier: &str) -> String {
    URL_SAFE_NO_PAD.encode(Sha256::digest(verifier.as_bytes()))
}

/// `again`: the person has to prove who they are although the browser may still be signed in at
/// the provider. The server refuses what a session from before "sign out everywhere" gives
/// (ADR-035), and the provider would answer with that session.
pub fn authorization_url(
    provider: &Provider,
    redirect_uri: &str,
    state: &str,
    challenge: &str,
    again: bool,
) -> Result<Url, OidcError> {
    let mut url = checked_endpoint(
        "authorization endpoint",
        &provider.metadata.authorization_endpoint,
    )?;
    {
        let mut query = url.query_pairs_mut();
        query
            .append_pair("response_type", "code")
            .append_pair("client_id", provider.client_id())
            .append_pair("redirect_uri", redirect_uri)
            .append_pair("scope", &provider.sign_in.scopes.join(" "))
            .append_pair("state", state)
            .append_pair("code_challenge", challenge)
            .append_pair("code_challenge_method", "S256");
        if let Some(audience) = &provider.sign_in.audience {
            query.append_pair("audience", audience);
        }
        if again {
            query.append_pair("prompt", "login");
        }
    }
    Ok(url)
}

#[derive(Debug, Clone, Deserialize)]
pub struct TokenResponse {
    pub access_token: String,
    #[serde(default)]
    pub token_type: Option<String>,
    #[serde(default)]
    pub expires_in: Option<u64>,
    #[serde(default)]
    pub refresh_token: Option<String>,
}

#[derive(Debug, Deserialize)]
struct TokenErrorResponse {
    error: String,
}

/// OAuth errors (RFC 6749 §5.2) that mean the grant or the client will not work again.
const PERMANENT_ERRORS: [&str; 3] = ["invalid_grant", "invalid_client", "unauthorized_client"];

/// What a failed token request means. Only an OAuth error answer (400, or 401 for the client)
/// naming a permanent error is a refusal; a busy provider (429, 5xx), a timeout (408), a proxy's
/// page or any other answer is worth trying again later.
fn token_error(status: u16, body: &[u8]) -> OidcError {
    match serde_json::from_slice::<TokenErrorResponse>(body) {
        Ok(answer)
            if matches!(status, 400 | 401) && PERMANENT_ERRORS.contains(&answer.error.as_str()) =>
        {
            OidcError::Refused(answer.error)
        }
        Ok(answer) => OidcError::Provider(format!("status {status}, {}", answer.error)),
        Err(_) => OidcError::Provider(format!("status {status}")),
    }
}

async fn token_request(
    http: &reqwest::Client,
    provider: &Provider,
    form: &[(&str, &str)],
) -> Result<TokenResponse, OidcError> {
    let response = http
        .post(&provider.metadata.token_endpoint)
        .header("Accept", "application/json")
        .form(form)
        .send()
        .await
        .map_err(|error| OidcError::ProviderUnreachable(error.without_url().to_string()))?;
    let status = response.status();
    if status.is_success() {
        let tokens: TokenResponse = response
            .json()
            .await
            .map_err(|_| OidcError::Provider("unexpected token response".into()))?;
        if let Some(kind) = &tokens.token_type
            && !kind.eq_ignore_ascii_case("bearer")
        {
            return Err(OidcError::Provider(format!(
                "unsupported token type {kind}"
            )));
        }
        return Ok(tokens);
    }
    let body = response.bytes().await.unwrap_or_default();
    Err(token_error(status.as_u16(), &body))
}

pub async fn exchange_code(
    http: &reqwest::Client,
    provider: &Provider,
    code: &str,
    redirect_uri: &str,
    verifier: &str,
) -> Result<TokenResponse, OidcError> {
    token_request(
        http,
        provider,
        &[
            ("grant_type", "authorization_code"),
            ("code", code),
            ("redirect_uri", redirect_uri),
            ("client_id", provider.client_id()),
            ("code_verifier", verifier),
        ],
    )
    .await
}

pub async fn refresh(
    http: &reqwest::Client,
    provider: &Provider,
    refresh_token: &str,
) -> Result<TokenResponse, OidcError> {
    token_request(
        http,
        provider,
        &[
            ("grant_type", "refresh_token"),
            ("refresh_token", refresh_token),
            ("client_id", provider.client_id()),
        ],
    )
    .await
}

/// Revokes a refresh token where the provider offers revocation (RFC 7009). Best effort: the
/// token is deleted locally whatever the provider answers.
pub async fn revoke(http: &reqwest::Client, provider: &Provider, refresh_token: &str) {
    let Some(endpoint) = &provider.metadata.revocation_endpoint else {
        return;
    };
    let outcome = http
        .post(endpoint)
        .form(&[
            ("token", refresh_token),
            ("token_type_hint", "refresh_token"),
            ("client_id", provider.client_id()),
        ])
        .timeout(std::time::Duration::from_secs(5))
        .send()
        .await;
    if let Err(error) = outcome {
        log::warn!(
            "the provider did not confirm the sign-out: {}",
            error.without_url()
        );
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn provider() -> Provider {
        Provider {
            sign_in: OidcSignIn {
                issuer: "https://login.example.org/realms/research".into(),
                desktop_client_id: "research-desktop".into(),
                scopes: vec!["openid".into(), "offline_access".into()],
                audience: Some("https://api.example.org".into()),
            },
            metadata: ProviderMetadata {
                issuer: "https://login.example.org/realms/research".into(),
                authorization_endpoint: "https://login.example.org/auth?kc_idp_hint=x".into(),
                token_endpoint: "https://login.example.org/token".into(),
                revocation_endpoint: None,
            },
        }
    }

    #[test]
    fn the_pkce_challenge_is_the_s256_of_the_verifier() {
        // RFC 7636, appendix B.
        assert_eq!(
            s256("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk"),
            "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
        );
        let pkce = Pkce::generate();
        assert_eq!(pkce.verifier.len(), 43);
        assert_eq!(pkce.challenge, s256(&pkce.verifier));
        assert_ne!(Pkce::generate().verifier, pkce.verifier);
    }

    #[test]
    fn the_authorization_url_asks_for_a_code_with_pkce() {
        let url = authorization_url(
            &provider(),
            "http://127.0.0.1:50123/callback",
            "the-state",
            "the-challenge",
            false,
        )
        .unwrap();
        let query: std::collections::HashMap<_, _> = url.query_pairs().into_owned().collect();

        assert_eq!(url.host_str(), Some("login.example.org"));
        assert_eq!(query["kc_idp_hint"], "x");
        assert_eq!(query["response_type"], "code");
        assert_eq!(query["client_id"], "research-desktop");
        assert_eq!(query["redirect_uri"], "http://127.0.0.1:50123/callback");
        assert_eq!(query["scope"], "openid offline_access");
        assert_eq!(query["state"], "the-state");
        assert_eq!(query["code_challenge"], "the-challenge");
        assert_eq!(query["code_challenge_method"], "S256");
        assert_eq!(query["audience"], "https://api.example.org");
        assert!(!query.contains_key("prompt"));
    }

    #[test]
    fn signing_in_again_asks_the_provider_to_check_the_person() {
        let url = authorization_url(&provider(), "http://127.0.0.1:1/callback", "s", "c", true);

        assert!(
            url.unwrap()
                .query_pairs()
                .any(|(name, value)| name == "prompt" && value == "login")
        );
    }

    #[test]
    fn endpoints_must_be_https_unless_on_this_computer() {
        assert!(checked_endpoint("token endpoint", "https://login.example.org/token").is_ok());
        assert!(checked_endpoint("token endpoint", "http://127.0.0.1:8080/token").is_ok());
        assert!(checked_endpoint("token endpoint", "http://login.example.org/token").is_err());
        assert!(checked_endpoint("token endpoint", "not a url").is_err());
    }

    #[test]
    fn only_a_permanent_oauth_error_refuses_the_grant() {
        let refused = |status, body: &str| {
            matches!(token_error(status, body.as_bytes()), OidcError::Refused(_))
        };

        assert!(refused(
            400,
            r#"{"error":"invalid_grant","error_description":"expired"}"#
        ));
        assert!(refused(401, r#"{"error":"invalid_client"}"#));
        assert!(refused(400, r#"{"error":"unauthorized_client"}"#));

        // Worth trying again: busy, timed out, a proxy's page, a passing or unknown error.
        assert!(!refused(429, r#"{"error":"invalid_grant"}"#));
        assert!(!refused(429, r#"{"error":"slow_down"}"#));
        assert!(!refused(408, ""));
        assert!(!refused(
            401,
            "<html><body>Proxy authentication required</body></html>"
        ));
        assert!(!refused(403, "Forbidden"));
        assert!(!refused(400, r#"{"error":"invalid_request"}"#));
        assert!(!refused(503, r#"{"error":"temporarily_unavailable"}"#));
        assert!(!refused(500, ""));
        assert_eq!(
            token_error(429, b"{\"error\":\"slow_down\"}"),
            OidcError::Provider("status 429, slow_down".into())
        );
    }

    #[test]
    fn the_server_meta_is_read_for_both_sign_in_methods() {
        let dev: ServerMeta =
            serde_json::from_str(r#"{"version":"0.1.0","sign_in":{"mode":"dev"}}"#).unwrap();
        assert!(matches!(dev.sign_in, SignInMethod::Dev));

        let oidc: ServerMeta = serde_json::from_str(
            r#"{"api_version":"1","sign_in":{"mode":"oidc","issuer":"https://x","web_client_id":"w",
                "desktop_client_id":"d","scopes":["openid"],"audience":null}}"#,
        )
        .unwrap();
        let SignInMethod::Oidc(method) = oidc.sign_in else {
            panic!("expected oidc");
        };
        assert_eq!(method.desktop_client_id, "d");
        assert_eq!(method.audience, None);
    }
}
