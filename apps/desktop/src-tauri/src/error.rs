//! The error every app command rejects with: `{ code, message }` (docs/architecture/desktop.md §2).

use serde::Serialize;

/// A refused or failed command. `code` is stable for the web app to branch on; `message` is a
/// sentence for the person using the app.
#[derive(Debug, Clone, PartialEq, Eq, Serialize, thiserror::Error)]
#[error("{code}: {message}")]
pub struct CommandError {
    pub code: String,
    pub message: String,
}

impl CommandError {
    pub fn new(code: &str, message: impl Into<String>) -> Self {
        Self {
            code: code.to_owned(),
            message: message.into(),
        }
    }
}

pub type CommandResult<T> = Result<T, CommandError>;
