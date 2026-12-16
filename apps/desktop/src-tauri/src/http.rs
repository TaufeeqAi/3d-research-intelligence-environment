//! The HTTP client Rust uses for sign-in: the server's `/api/v1/meta` and the OpenID provider.
//! The webview never uses it; its own requests go straight to the server under the CSP.

use std::sync::Once;
use std::time::Duration;

/// Installs the TLS crypto provider once per process (ring, the same as the updater's).
pub fn install_crypto_provider() {
    static PROVIDER: Once = Once::new();
    PROVIDER.call_once(|| {
        // ring is what tauri-plugin-updater installs too, so the process has one provider and no
        // aws-lc build dependencies. rustls 0.23.48 deprecated it for lacking post-quantum key
        // exchange; move both to a post-quantum provider when the updater does.
        #[allow(deprecated)]
        let provider = rustls::crypto::ring::default_provider();
        // Fails only when another provider was installed first, which is fine.
        let _ = provider.install_default();
    });
}

pub fn client() -> reqwest::Client {
    install_crypto_provider();
    reqwest::Client::builder()
        .user_agent(concat!(
            "ResearchIntelligenceDesktop/",
            env!("CARGO_PKG_VERSION")
        ))
        .connect_timeout(Duration::from_secs(10))
        .timeout(Duration::from_secs(30))
        // A redirect could lead sign-in to another origin; endpoints are used as published.
        .redirect(reqwest::redirect::Policy::none())
        .build()
        .expect("the HTTP client configuration is valid")
}
