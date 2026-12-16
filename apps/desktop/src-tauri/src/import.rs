//! Local PDF import (ADR-029, "Native surface"). The webview never sees a path: Rust opens the
//! native dialog or receives a drop, and hands out one-time handles with a name and a size. A
//! handle is read once, after the size limit and the PDF signature are checked.

use std::collections::HashMap;
use std::fs::File;
use std::io::{self, Read};
use std::path::{Path, PathBuf};
use std::sync::Mutex;
use std::time::{Duration, Instant};

use serde::Serialize;

use crate::auth::oidc::random_token;
use crate::error::CommandError;

/// The largest file the app reads into memory. The server applies its own, usually smaller,
/// upload limit.
pub const MAX_IMPORT_BYTES: u64 = 256 * 1024 * 1024;
/// A PDF's `%PDF-` header may follow a little leading garbage (ISO 32000-2, §7.5.2).
const SIGNATURE_WINDOW: usize = 1024;
/// Handles not read within this time are forgotten.
const HANDLE_LIFETIME: Duration = Duration::from_secs(30 * 60);

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct PickedFile {
    pub token: String,
    pub name: String,
    pub size: u64,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum RejectReason {
    NotAPdf,
    TooLarge,
    NotAFile,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct Rejected {
    pub name: String,
    pub reason: RejectReason,
}

/// The payload of `import://dropped`.
#[derive(Debug, Clone, PartialEq, Eq, Default, Serialize)]
pub struct Dropped {
    pub accepted: Vec<PickedFile>,
    pub rejected: Vec<Rejected>,
}

struct Handle {
    path: PathBuf,
    issued: Instant,
}

pub struct ImportRegistry {
    handles: Mutex<HashMap<String, Handle>>,
    max_bytes: u64,
}

impl Default for ImportRegistry {
    fn default() -> Self {
        Self::new(MAX_IMPORT_BYTES)
    }
}

fn display_name(path: &Path) -> String {
    path.file_name()
        .map(|name| name.to_string_lossy().into_owned())
        .unwrap_or_else(|| "document.pdf".to_owned())
}

fn has_pdf_signature(head: &[u8]) -> bool {
    head.windows(5).any(|window| window == b"%PDF-")
}

fn read_head(file: &mut File) -> io::Result<Vec<u8>> {
    let mut head = Vec::with_capacity(SIGNATURE_WINDOW);
    file.by_ref()
        .take(SIGNATURE_WINDOW as u64)
        .read_to_end(&mut head)?;
    Ok(head)
}

impl ImportRegistry {
    pub fn new(max_bytes: u64) -> Self {
        Self {
            handles: Mutex::new(HashMap::new()),
            max_bytes,
        }
    }

    /// Registers a file the person chose and returns its handle.
    pub fn register(&self, path: PathBuf, size: u64) -> PickedFile {
        let token = random_token(18);
        let name = display_name(&path);
        let mut handles = self.handles.lock().expect("import handles lock");
        handles.retain(|_, handle| handle.issued.elapsed() < HANDLE_LIFETIME);
        handles.insert(
            token.clone(),
            Handle {
                path,
                issued: Instant::now(),
            },
        );
        PickedFile { token, name, size }
    }

    /// Registers files from the dialog. Sizes are read now; checks run when a file is read.
    pub fn register_picked(&self, paths: Vec<PathBuf>) -> Vec<PickedFile> {
        paths
            .into_iter()
            .filter_map(|path| {
                let metadata = std::fs::metadata(&path).ok()?;
                metadata
                    .is_file()
                    .then(|| self.register(path, metadata.len()))
            })
            .collect()
    }

    /// Sorts dropped paths into importable PDFs and refusals.
    pub fn register_dropped(&self, paths: Vec<PathBuf>) -> Dropped {
        let mut dropped = Dropped::default();
        for path in paths {
            let name = display_name(&path);
            match self.check(&path) {
                Ok(size) => dropped.accepted.push(self.register(path, size)),
                Err(reason) => dropped.rejected.push(Rejected { name, reason }),
            }
        }
        dropped
    }

    fn check(&self, path: &Path) -> Result<u64, RejectReason> {
        let metadata = std::fs::metadata(path).map_err(|_| RejectReason::NotAFile)?;
        if !metadata.is_file() {
            return Err(RejectReason::NotAFile);
        }
        if metadata.len() > self.max_bytes {
            return Err(RejectReason::TooLarge);
        }
        let mut file = File::open(path).map_err(|_| RejectReason::NotAFile)?;
        let head = read_head(&mut file).map_err(|_| RejectReason::NotAFile)?;
        if !has_pdf_signature(&head) {
            return Err(RejectReason::NotAPdf);
        }
        Ok(metadata.len())
    }

    /// Reads a handle's file once. The handle is gone afterwards, whatever the outcome.
    pub fn read(&self, token: &str) -> Result<Vec<u8>, CommandError> {
        let handle = self
            .handles
            .lock()
            .expect("import handles lock")
            .remove(token)
            .filter(|handle| handle.issued.elapsed() < HANDLE_LIFETIME)
            .ok_or_else(|| {
                CommandError::new(
                    "unknown_file",
                    "This file is no longer available to the app. Choose it again.",
                )
            })?;
        let unreadable = |error: io::Error| {
            log::warn!("an imported file could not be read: {error}");
            CommandError::new("unreadable", "The file could not be read.")
        };
        let too_large = || {
            CommandError::new(
                "too_large",
                format!(
                    "The file is larger than {} MB.",
                    self.max_bytes / (1024 * 1024)
                ),
            )
        };
        let mut file = File::open(&handle.path).map_err(unreadable)?;
        if file.metadata().map_err(unreadable)?.len() > self.max_bytes {
            return Err(too_large());
        }
        let mut bytes = read_head(&mut file).map_err(unreadable)?;
        if !has_pdf_signature(&bytes) {
            return Err(CommandError::new("not_a_pdf", "The file is not a PDF."));
        }
        // Read at most one byte past the limit, so a file that grew is refused too.
        file.take(self.max_bytes + 1 - bytes.len() as u64)
            .read_to_end(&mut bytes)
            .map_err(unreadable)?;
        if bytes.len() as u64 > self.max_bytes {
            return Err(too_large());
        }
        Ok(bytes)
    }

    pub fn discard(&self, tokens: &[String]) {
        let mut handles = self.handles.lock().expect("import handles lock");
        for token in tokens {
            handles.remove(token);
        }
    }
}

/// Paths named for the end-to-end tests: RESEARCH_DESKTOP_E2E_PICK, separated like PATH.
#[cfg(feature = "e2e")]
pub fn e2e_picked_paths() -> Option<Vec<PathBuf>> {
    std::env::var_os("RESEARCH_DESKTOP_E2E_PICK")
        .map(|value| std::env::split_paths(&value).collect::<Vec<_>>())
        .filter(|paths| !paths.is_empty())
}

#[cfg(test)]
mod tests {
    use super::*;

    struct Files(PathBuf);

    impl Files {
        fn new(name: &str) -> Self {
            let dir = std::env::temp_dir().join(format!(
                "research-desktop-import-{name}-{}",
                std::process::id()
            ));
            let _ = std::fs::remove_dir_all(&dir);
            std::fs::create_dir_all(&dir).unwrap();
            Self(dir)
        }

        fn write(&self, name: &str, bytes: &[u8]) -> PathBuf {
            let path = self.0.join(name);
            std::fs::write(&path, bytes).unwrap();
            path
        }
    }

    impl Drop for Files {
        fn drop(&mut self) {
            let _ = std::fs::remove_dir_all(&self.0);
        }
    }

    const PDF: &[u8] = b"%PDF-1.7\n1 0 obj << >> endobj\n%%EOF\n";

    #[test]
    fn a_handle_reads_its_pdf_once() {
        let files = Files::new("once");
        let registry = ImportRegistry::default();
        let path = files.write("paper.pdf", PDF);

        let picked = registry.register_picked(vec![path]);

        assert_eq!(picked.len(), 1);
        assert_eq!(picked[0].name, "paper.pdf");
        assert_eq!(picked[0].size, PDF.len() as u64);
        assert_eq!(registry.read(&picked[0].token).unwrap(), PDF);
        assert_eq!(
            registry.read(&picked[0].token).unwrap_err().code,
            "unknown_file"
        );
        assert_eq!(registry.read("made-up").unwrap_err().code, "unknown_file");
    }

    #[test]
    fn a_file_that_is_not_a_pdf_or_too_large_is_refused_on_reading() {
        let files = Files::new("refuse");
        let registry = ImportRegistry::new(64);
        let text = files.write("notes.pdf", b"just some text, renamed");
        let large = files.write("large.pdf", &[PDF, &[b' '; 100]].concat());
        let leading = files.write("leading.pdf", &[b"\x00\x00junk".as_slice(), PDF].concat());

        let picked = registry.register_picked(vec![text, large, leading]);

        assert_eq!(
            registry.read(&picked[0].token).unwrap_err().code,
            "not_a_pdf"
        );
        assert_eq!(
            registry.read(&picked[1].token).unwrap_err().code,
            "too_large"
        );
        assert!(registry.read(&picked[2].token).is_ok());
    }

    #[test]
    fn dropped_files_are_sorted_into_pdfs_and_refusals() {
        let files = Files::new("drop");
        let registry = ImportRegistry::new(64);
        let pdf = files.write("a.pdf", PDF);
        let text = files.write("b.txt", b"hello");
        let large = files.write("c.pdf", &[PDF, &[b' '; 100]].concat());
        let folder = files.0.join("folder");
        std::fs::create_dir_all(&folder).unwrap();

        let dropped =
            registry.register_dropped(vec![pdf, text, large, folder, files.0.join("gone.pdf")]);

        assert_eq!(dropped.accepted.len(), 1);
        assert_eq!(dropped.accepted[0].name, "a.pdf");
        assert_eq!(
            dropped.rejected,
            vec![
                Rejected {
                    name: "b.txt".into(),
                    reason: RejectReason::NotAPdf
                },
                Rejected {
                    name: "c.pdf".into(),
                    reason: RejectReason::TooLarge
                },
                Rejected {
                    name: "folder".into(),
                    reason: RejectReason::NotAFile
                },
                Rejected {
                    name: "gone.pdf".into(),
                    reason: RejectReason::NotAFile
                },
            ]
        );
        let payload = serde_json::to_value(&dropped).unwrap();
        assert_eq!(payload["rejected"][0]["reason"], "not_a_pdf");
        assert_eq!(payload["accepted"][0]["size"], PDF.len());
    }

    #[test]
    fn discarded_handles_cannot_be_read() {
        let files = Files::new("discard");
        let registry = ImportRegistry::default();
        let picked = registry.register_picked(vec![files.write("a.pdf", PDF)]);

        registry.discard(&[picked[0].token.clone()]);

        assert_eq!(
            registry.read(&picked[0].token).unwrap_err().code,
            "unknown_file"
        );
    }

    #[test]
    fn a_file_removed_after_picking_is_unreadable() {
        let files = Files::new("removed");
        let registry = ImportRegistry::default();
        let path = files.write("a.pdf", PDF);
        let picked = registry.register_picked(vec![path.clone()]);
        std::fs::remove_file(path).unwrap();

        assert_eq!(
            registry.read(&picked[0].token).unwrap_err().code,
            "unreadable"
        );
    }
}
