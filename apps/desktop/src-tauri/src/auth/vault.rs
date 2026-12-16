//! Where the refresh token lives: the OS credential store (Windows Credential Manager, macOS
//! Keychain, Secret Service on Linux), or this process's memory when no store is available, so
//! the session then ends with the app (ADR-029).

use std::collections::HashMap;
use std::sync::{Arc, Mutex};

/// The service name entries are stored under.
pub const SERVICE: &str = "app.researchintelligence.desktop";

#[derive(Debug, Clone, PartialEq, Eq, thiserror::Error)]
pub enum StoreError {
    #[error("the credential store is not available: {0}")]
    Unavailable(String),
}

/// A place for secrets, keyed by account. Calls may block (D-Bus, Keychain prompts), so async
/// code runs them on a blocking thread.
pub trait SecretStore: Send + Sync {
    fn get(&self, account: &str) -> Result<Option<String>, StoreError>;
    fn set(&self, account: &str, secret: &str) -> Result<(), StoreError>;
    fn delete(&self, account: &str) -> Result<(), StoreError>;
}

/// The OS credential store through the `keyring` crate.
pub struct KeyringStore {
    service: String,
    builder: Option<Box<keyring::credential::CredentialBuilder>>,
    // One entry per account, reused, so a store keeps its credentials for the whole process
    // (the mock store used in tests forgets them otherwise).
    entries: Mutex<HashMap<String, Arc<keyring::Entry>>>,
}

impl KeyringStore {
    /// The platform's store.
    pub fn platform() -> Self {
        Self {
            service: SERVICE.to_owned(),
            builder: None,
            entries: Mutex::new(HashMap::new()),
        }
    }

    /// A store built by the given credential builder (tests use keyring's mock builder).
    pub fn with_builder(builder: Box<keyring::credential::CredentialBuilder>) -> Self {
        Self {
            service: SERVICE.to_owned(),
            builder: Some(builder),
            entries: Mutex::new(HashMap::new()),
        }
    }

    fn entry(&self, account: &str) -> Result<Arc<keyring::Entry>, StoreError> {
        let mut entries = self.entries.lock().expect("keyring entries lock");
        if let Some(entry) = entries.get(account) {
            return Ok(entry.clone());
        }
        let entry = match &self.builder {
            Some(builder) => builder
                .build(None, &self.service, account)
                .map(keyring::Entry::new_with_credential),
            None => keyring::Entry::new(&self.service, account),
        }
        .map_err(|error| StoreError::Unavailable(error.to_string()))?;
        let entry = Arc::new(entry);
        entries.insert(account.to_owned(), entry.clone());
        Ok(entry)
    }
}

impl SecretStore for KeyringStore {
    fn get(&self, account: &str) -> Result<Option<String>, StoreError> {
        match self.entry(account)?.get_password() {
            Ok(secret) => Ok(Some(secret)),
            Err(keyring::Error::NoEntry) => Ok(None),
            // Not text, so not a token this app wrote; reading it again will not help.
            Err(keyring::Error::BadEncoding(_)) => {
                log::warn!("the stored session is not readable text and is ignored");
                Ok(None)
            }
            // A locked collection, a refused Keychain prompt, no Secret Service: may pass.
            Err(error) => Err(StoreError::Unavailable(error.to_string())),
        }
    }

    fn set(&self, account: &str, secret: &str) -> Result<(), StoreError> {
        self.entry(account)?
            .set_password(secret)
            .map_err(|error| StoreError::Unavailable(error.to_string()))
    }

    fn delete(&self, account: &str) -> Result<(), StoreError> {
        match self.entry(account)?.delete_credential() {
            Ok(()) | Err(keyring::Error::NoEntry) => Ok(()),
            Err(error) => Err(StoreError::Unavailable(error.to_string())),
        }
    }
}

/// The refresh token's home: the store when it works, memory otherwise.
#[derive(Clone)]
pub struct Vault {
    store: Arc<dyn SecretStore>,
    memory: Arc<Mutex<HashMap<String, String>>>,
}

impl Vault {
    pub fn new(store: Arc<dyn SecretStore>) -> Self {
        Self {
            store,
            memory: Arc::new(Mutex::new(HashMap::new())),
        }
    }

    /// Keeps a secret. Returns true when the OS store holds it, false when only this process
    /// does (the store failed, so the session ends when the app closes).
    pub fn put(&self, account: &str, secret: &str) -> bool {
        match self.store.set(account, secret) {
            Ok(()) => {
                self.memory.lock().expect("vault lock").remove(account);
                true
            }
            Err(error) => {
                log::warn!(
                    "the credential store is unavailable, so the session lasts until the app closes: {error}"
                );
                self.memory
                    .lock()
                    .expect("vault lock")
                    .insert(account.to_owned(), secret.to_owned());
                false
            }
        }
    }

    /// The secret: `Ok(None)` when none is kept, an error when the store cannot be read now
    /// (locked, a prompt refused), which says nothing about whether a secret exists.
    pub fn get(&self, account: &str) -> Result<Option<String>, StoreError> {
        if let Some(secret) = self.memory.lock().expect("vault lock").get(account) {
            return Ok(Some(secret.clone()));
        }
        self.store.get(account)
    }

    pub fn delete(&self, account: &str) {
        self.memory.lock().expect("vault lock").remove(account);
        if let Err(error) = self.store.delete(account) {
            log::warn!("the stored session could not be deleted: {error}");
        }
    }

    /// Whether the OS store answers at all (for diagnostics).
    pub fn store_available(&self) -> bool {
        self.store.get("diagnostics-probe").is_ok()
    }
}

#[cfg(test)]
pub mod testing {
    use super::*;

    /// A store that always fails, as on a Linux desktop without a Secret Service.
    pub struct BrokenStore;

    impl SecretStore for BrokenStore {
        fn get(&self, _: &str) -> Result<Option<String>, StoreError> {
            Err(StoreError::Unavailable("no secret service".into()))
        }
        fn set(&self, _: &str, _: &str) -> Result<(), StoreError> {
            Err(StoreError::Unavailable("no secret service".into()))
        }
        fn delete(&self, _: &str) -> Result<(), StoreError> {
            Err(StoreError::Unavailable("no secret service".into()))
        }
    }

    pub fn mock_store() -> KeyringStore {
        KeyringStore::with_builder(keyring::mock::default_credential_builder())
    }

    /// A working store that can be made to fail, as when the keychain is locked for a while.
    pub struct FlakyStore {
        inner: KeyringStore,
        pub failing: std::sync::atomic::AtomicBool,
    }

    impl FlakyStore {
        /// A store that works until told to fail.
        pub fn working() -> Self {
            Self {
                inner: mock_store(),
                failing: std::sync::atomic::AtomicBool::new(false),
            }
        }

        pub fn fail(&self, failing: bool) {
            self.failing
                .store(failing, std::sync::atomic::Ordering::SeqCst);
        }

        fn check(&self) -> Result<(), StoreError> {
            if self.failing.load(std::sync::atomic::Ordering::SeqCst) {
                Err(StoreError::Unavailable("the keychain is locked".into()))
            } else {
                Ok(())
            }
        }
    }

    impl SecretStore for FlakyStore {
        fn get(&self, account: &str) -> Result<Option<String>, StoreError> {
            self.check()?;
            self.inner.get(account)
        }
        fn set(&self, account: &str, secret: &str) -> Result<(), StoreError> {
            self.check()?;
            self.inner.set(account, secret)
        }
        fn delete(&self, account: &str) -> Result<(), StoreError> {
            self.check()?;
            self.inner.delete(account)
        }
    }
}

#[cfg(test)]
mod tests {
    use super::testing::{BrokenStore, mock_store};
    use super::*;

    #[test]
    fn the_os_store_keeps_deletes_and_reports_missing_secrets() {
        let store = mock_store();

        assert_eq!(store.get("a"), Ok(None));
        store.set("a", "refresh-1").unwrap();
        store.set("b", "refresh-2").unwrap();
        assert_eq!(store.get("a"), Ok(Some("refresh-1".into())));
        store.set("a", "refresh-3").unwrap();
        assert_eq!(store.get("a"), Ok(Some("refresh-3".into())));
        store.delete("a").unwrap();
        store.delete("a").unwrap();
        assert_eq!(store.get("a"), Ok(None));
        assert_eq!(store.get("b"), Ok(Some("refresh-2".into())));
    }

    #[test]
    fn the_vault_uses_the_os_store_when_it_works() {
        let vault = Vault::new(Arc::new(mock_store()));

        assert!(vault.put("account", "refresh"));
        assert_eq!(vault.get("account"), Ok(Some("refresh".into())));
        assert!(vault.memory.lock().unwrap().is_empty());
        vault.delete("account");
        assert_eq!(vault.get("account"), Ok(None));
    }

    #[test]
    fn without_a_store_the_secret_lives_only_in_memory() {
        let vault = Vault::new(Arc::new(BrokenStore));

        assert!(!vault.put("account", "refresh"));
        assert_eq!(vault.get("account"), Ok(Some("refresh".into())));
        assert!(!vault.store_available());
        vault.delete("account");
        assert!(vault.memory.lock().unwrap().is_empty());
        // Nothing in memory, and the store cannot say: that is not "no secret".
        assert!(matches!(
            vault.get("account"),
            Err(StoreError::Unavailable(_))
        ));
    }

    #[test]
    fn a_store_that_cannot_be_read_now_is_not_an_empty_store() {
        let store = Arc::new(super::testing::FlakyStore::working());
        let vault = Vault::new(store.clone());
        assert!(vault.put("account", "refresh"));

        store.fail(true);
        assert!(matches!(
            vault.get("account"),
            Err(StoreError::Unavailable(_))
        ));
        store.fail(false);
        assert_eq!(vault.get("account"), Ok(Some("refresh".into())));
        assert_eq!(vault.get("other"), Ok(None));
    }
}
