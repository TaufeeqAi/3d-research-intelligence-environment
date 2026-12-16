//! The one-shot loopback redirect of the desktop sign-in (RFC 8252 §7.3): a listener on
//! `127.0.0.1` on a port the system picks, which waits for the provider to send the browser
//! back with a code.

use std::collections::HashMap;
use std::time::Duration;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::{TcpListener, TcpStream};
use tokio::sync::{mpsc, oneshot};
use url::Url;

const CALLBACK_PATH: &str = "/callback";
const MAX_REQUEST_HEAD: usize = 16 * 1024;
const READ_TIMEOUT: Duration = Duration::from_secs(10);

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum CallbackError {
    #[error("the sign-in took too long")]
    TimedOut,
    #[error("the sign-in was cancelled")]
    Cancelled,
    #[error("the provider answered {0}")]
    Provider(String),
    #[error("the sign-in could not listen for the browser: {0}")]
    Listener(String),
}

pub struct Loopback {
    listener: TcpListener,
    redirect_uri: String,
}

impl Loopback {
    pub async fn bind() -> Result<Self, CallbackError> {
        let listener = TcpListener::bind(("127.0.0.1", 0))
            .await
            .map_err(|error| CallbackError::Listener(error.to_string()))?;
        let port = listener
            .local_addr()
            .map_err(|error| CallbackError::Listener(error.to_string()))?
            .port();
        Ok(Self {
            listener,
            redirect_uri: format!("http://127.0.0.1:{port}{CALLBACK_PATH}"),
        })
    }

    pub fn redirect_uri(&self) -> &str {
        &self.redirect_uri
    }

    /// Waits for the browser to arrive with the expected `state`, and returns the code. Only
    /// that request ends the wait: anything else (a favicon, a stray probe, a callback without
    /// the right `state`, with or without an `error`) is answered and the wait goes on, so
    /// another program on this computer can neither end the sign-in nor slip in a code.
    pub async fn wait_for_code(
        self,
        expected_state: &str,
        timeout: Duration,
        cancel: oneshot::Receiver<()>,
    ) -> Result<String, CallbackError> {
        // Each connection is read on its own task, so one that never sends a request cannot
        // hold up the browser's.
        let (found, mut outcomes) = mpsc::channel(1);
        let accept = async {
            loop {
                tokio::select! {
                    accepted = self.listener.accept() => {
                        let Ok((stream, _)) = accepted else {
                            continue;
                        };
                        let found = found.clone();
                        let expected_state = expected_state.to_owned();
                        tokio::spawn(async move {
                            if let Some(outcome) = handle(stream, &expected_state).await {
                                let _ = found.send(outcome).await;
                            }
                        });
                    }
                    Some(outcome) = outcomes.recv() => return outcome,
                }
            }
        };
        tokio::select! {
            outcome = tokio::time::timeout(timeout, accept) => {
                outcome.unwrap_or(Err(CallbackError::TimedOut))
            }
            _ = cancel => Err(CallbackError::Cancelled),
        }
    }
}

/// Answers one connection. None when it was not the callback.
async fn handle(
    mut stream: TcpStream,
    expected_state: &str,
) -> Option<Result<String, CallbackError>> {
    let head = tokio::time::timeout(READ_TIMEOUT, read_head(&mut stream))
        .await
        .ok()??;
    let target = head.lines().next().and_then(|line| {
        let mut parts = line.split(' ');
        match (parts.next(), parts.next()) {
            (Some("GET"), Some(target)) => Some(target.to_owned()),
            _ => None,
        }
    })?;
    let url = Url::parse(&format!("http://127.0.0.1{target}")).ok()?;
    if url.path() != CALLBACK_PATH {
        respond(&mut stream, "404 Not Found", "Not found.").await;
        return None;
    }
    let query: HashMap<String, String> = url.query_pairs().into_owned().collect();
    if query.get("state").map(String::as_str) != Some(expected_state) {
        respond(
            &mut stream,
            "400 Bad Request",
            "This is not the sign-in Research Intelligence is waiting for. Return to the app.",
        )
        .await;
        return None;
    }
    let outcome = if let Some(error) = query.get("error") {
        Err(CallbackError::Provider(error.clone()))
    } else if let Some(code) = query.get("code").filter(|code| !code.is_empty()) {
        Ok(code.clone())
    } else {
        Err(CallbackError::Provider("no code".into()))
    };
    let message = match &outcome {
        Ok(_) => "You are signed in. You can close this tab and return to Research Intelligence.",
        Err(_) => "Sign-in did not finish. Return to Research Intelligence and try again.",
    };
    respond(&mut stream, "200 OK", message).await;
    Some(outcome)
}

async fn read_head(stream: &mut TcpStream) -> Option<String> {
    let mut buffer = Vec::with_capacity(1024);
    let mut chunk = [0_u8; 1024];
    loop {
        let read = stream.read(&mut chunk).await.ok()?;
        if read == 0 {
            return None;
        }
        buffer.extend_from_slice(&chunk[..read]);
        if buffer.windows(4).any(|window| window == b"\r\n\r\n") {
            return String::from_utf8(buffer).ok();
        }
        if buffer.len() > MAX_REQUEST_HEAD {
            return None;
        }
    }
}

async fn respond(stream: &mut TcpStream, status: &str, message: &str) {
    let body = format!(
        "<!doctype html><html lang=\"en\"><head><meta charset=\"utf-8\"><title>Research Intelligence</title></head>\
         <body style=\"font-family:system-ui,sans-serif;display:grid;place-items:center;min-height:90vh;margin:0\">\
         <p style=\"max-width:28rem;text-align:center;font-size:1.05rem\">{message}</p></body></html>"
    );
    let response = format!(
        "HTTP/1.1 {status}\r\nContent-Type: text/html; charset=utf-8\r\nContent-Length: {}\r\n\
         Cache-Control: no-store\r\nContent-Security-Policy: default-src 'none'; style-src 'unsafe-inline'\r\n\
         Referrer-Policy: no-referrer\r\nConnection: close\r\n\r\n{body}",
        body.len()
    );
    let _ = stream.write_all(response.as_bytes()).await;
    let _ = stream.shutdown().await;
}

#[cfg(test)]
mod tests {
    use super::*;

    async fn get(url: &str) -> String {
        let url = Url::parse(url).unwrap();
        let mut stream = TcpStream::connect((url.host_str().unwrap(), url.port().unwrap()))
            .await
            .unwrap();
        let target = match url.query() {
            Some(query) => format!("{}?{query}", url.path()),
            None => url.path().to_owned(),
        };
        stream
            .write_all(format!("GET {target} HTTP/1.1\r\nHost: 127.0.0.1\r\n\r\n").as_bytes())
            .await
            .unwrap();
        let mut answer = String::new();
        stream.read_to_string(&mut answer).await.unwrap();
        answer
    }

    #[tokio::test]
    async fn the_code_comes_back_with_the_expected_state_after_stray_requests() {
        let loopback = Loopback::bind().await.unwrap();
        let base = loopback
            .redirect_uri()
            .trim_end_matches(CALLBACK_PATH)
            .to_owned();
        let callback = loopback.redirect_uri().to_owned();
        let (_keep, cancel) = oneshot::channel();
        let wait = tokio::spawn(async move {
            loopback
                .wait_for_code("s1", Duration::from_secs(5), cancel)
                .await
        });

        assert!(
            get(&format!("{base}/favicon.ico"))
                .await
                .starts_with("HTTP/1.1 404")
        );
        // A connection that never sends its request does not hold up the browser's.
        let port = Url::parse(&callback).unwrap().port().unwrap();
        let _stalled = TcpStream::connect(("127.0.0.1", port)).await.unwrap();
        let started = std::time::Instant::now();
        let page = get(&format!("{callback}?code=abc&state=s1")).await;
        assert!(started.elapsed() < READ_TIMEOUT / 2);

        assert!(page.starts_with("HTTP/1.1 200"));
        assert!(page.contains("close this tab"));
        assert_eq!(wait.await.unwrap(), Ok("abc".into()));
    }

    #[tokio::test]
    async fn callbacks_without_the_expected_state_neither_end_nor_answer_the_wait() {
        let loopback = Loopback::bind().await.unwrap();
        let callback = loopback.redirect_uri().to_owned();
        let (_keep, cancel) = oneshot::channel();
        let wait = tokio::spawn(async move {
            loopback
                .wait_for_code("expected", Duration::from_secs(5), cancel)
                .await
        });

        // Another program trying to end the sign-in, or to slip in its own code.
        for stray in [
            "?error=access_denied",
            "?error=access_denied&state=forged",
            "?code=planted",
            "?code=planted&state=forged",
            "?code=planted&state=",
            "",
        ] {
            let page = get(&format!("{callback}{stray}")).await;
            assert!(page.starts_with("HTTP/1.1 400"), "{stray}: {page}");
            assert!(page.contains("not the sign-in"));
        }
        tokio::time::sleep(Duration::from_millis(50)).await;
        assert!(!wait.is_finished());

        let page = get(&format!("{callback}?code=abc&state=expected")).await;

        assert!(page.starts_with("HTTP/1.1 200"));
        assert_eq!(wait.await.unwrap(), Ok("abc".into()));
    }

    #[tokio::test]
    async fn a_provider_error_timeout_and_cancel_end_the_wait() {
        let loopback = Loopback::bind().await.unwrap();
        let callback = loopback.redirect_uri().to_owned();
        let (_keep, cancel) = oneshot::channel();
        let wait = tokio::spawn(async move {
            loopback
                .wait_for_code("s", Duration::from_secs(5), cancel)
                .await
        });
        get(&format!("{callback}?error=access_denied&state=s")).await;
        assert_eq!(
            wait.await.unwrap(),
            Err(CallbackError::Provider("access_denied".into()))
        );

        let (_keep, cancel) = oneshot::channel();
        let loopback = Loopback::bind().await.unwrap();
        assert_eq!(
            loopback
                .wait_for_code("s", Duration::from_millis(50), cancel)
                .await,
            Err(CallbackError::TimedOut)
        );

        let (stop, cancel) = oneshot::channel();
        let loopback = Loopback::bind().await.unwrap();
        stop.send(()).unwrap();
        assert_eq!(
            loopback
                .wait_for_code("s", Duration::from_secs(5), cancel)
                .await,
            Err(CallbackError::Cancelled)
        );
    }
}
