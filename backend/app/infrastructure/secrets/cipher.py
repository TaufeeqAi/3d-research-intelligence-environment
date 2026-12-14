"""Envelope encryption of provider keys (ADR-027).

Each key gets its own random 256-bit data key and is encrypted with AES-256-GCM. The data key is
then encrypted ("wrapped") with the master key, which comes from the deployment's configuration
and is never written to the database. A database dump or backup therefore holds nothing that
opens a key on its own.

The encryption of the key is bound to its context (tenant, organization and credential, see
``secret_context``), so a sealed key copied into another row does not open. The wrapping of the
data key is bound to the master key's id.

Master keys can be rotated: the previous ones stay configured while ``rewrap`` moves every data
key under the current one, which never touches the encrypted keys themselves. The id of a master
key is derived from the key, so configuration needs nothing but the keys.
"""

import base64
import binascii
import hashlib
import os
from collections.abc import Iterable

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.domain.ai.models import SealedSecret
from app.domain.common.errors import InvariantViolationError, UnavailableError

_KEY_BYTES = 32
_NONCE_BYTES = 12


def generate_master_key() -> str:
    """A new master key, base64-encoded, for RESEARCH_CREDENTIALS_KEY."""
    return base64.b64encode(os.urandom(_KEY_BYTES)).decode("ascii")


def parse_master_key(text: str) -> bytes:
    """Raises ValueError unless ``text`` is 32 bytes in standard or URL-safe base64."""
    value = text.strip()
    try:
        raw = base64.b64decode(value.replace("-", "+").replace("_", "/"), validate=True)
    except (binascii.Error, ValueError) as error:
        raise ValueError("a master key must be base64-encoded") from error
    if len(raw) != _KEY_BYTES:
        raise ValueError(f"a master key must be {_KEY_BYTES} bytes, not {len(raw)}")
    return raw


def master_key_id(key: bytes) -> str:
    """A short public name for a master key: it identifies the key without revealing it."""
    return hashlib.sha256(b"research-master-key-id:" + key).hexdigest()[:16]


class EnvelopeCipher:
    def __init__(self, current: bytes | None, previous: Iterable[bytes] = ()) -> None:
        self._current_id = master_key_id(current) if current is not None else None
        self._keys = {master_key_id(key): key for key in previous}
        if current is not None:
            self._keys[master_key_id(current)] = current

    @classmethod
    def from_config(cls, current: str | None, previous: str | None = None) -> EnvelopeCipher:
        """From the configured base64 values; ``previous`` is comma-separated."""
        old = [parse_master_key(part) for part in (previous or "").split(",") if part.strip()]
        return cls(parse_master_key(current) if current else None, old)

    @property
    def ready(self) -> bool:
        return self._current_id is not None

    @property
    def current_key_id(self) -> str | None:
        return self._current_id

    def seal(self, secret: str, context: bytes) -> SealedSecret:
        key_id = self._require_current()
        data_key = AESGCM.generate_key(bit_length=256)
        nonce = os.urandom(_NONCE_BYTES)
        ciphertext = AESGCM(data_key).encrypt(nonce, secret.encode("utf-8"), context)
        return SealedSecret(ciphertext, nonce, self._wrap(data_key, key_id), key_id)

    def open(self, sealed: SealedSecret, context: bytes) -> str:
        data_key = self._unwrap(sealed)
        try:
            plain = AESGCM(data_key).decrypt(sealed.nonce, sealed.ciphertext, context)
        except InvalidTag as error:
            raise InvariantViolationError(
                "a stored provider key failed its integrity check: it was altered or does not "
                "belong to this credential"
            ) from error
        return plain.decode("utf-8")

    def needs_rewrap(self, sealed: SealedSecret) -> bool:
        return sealed.key_id != self._current_id

    def rewrap(self, sealed: SealedSecret) -> SealedSecret:
        key_id = self._require_current()
        if sealed.key_id == key_id:
            return sealed
        data_key = self._unwrap(sealed)
        return SealedSecret(sealed.ciphertext, sealed.nonce, self._wrap(data_key, key_id), key_id)

    # ------------------------------------------------------------------------- internals
    def _require_current(self) -> str:
        if self._current_id is None:
            raise UnavailableError(
                "provider keys cannot be stored: this server has no master key "
                "(RESEARCH_CREDENTIALS_KEY)"
            )
        return self._current_id

    def _wrap(self, data_key: bytes, key_id: str) -> bytes:
        nonce = os.urandom(_NONCE_BYTES)
        wrapped = AESGCM(self._keys[key_id]).encrypt(nonce, data_key, _wrap_context(key_id))
        return nonce + wrapped

    def _unwrap(self, sealed: SealedSecret) -> bytes:
        master = self._keys.get(sealed.key_id)
        if master is None:
            raise UnavailableError(
                f"a stored provider key was sealed with master key {sealed.key_id}, which this "
                "server does not have; configure it in RESEARCH_CREDENTIALS_PREVIOUS_KEYS or "
                "enter the provider key again"
            )
        nonce, wrapped = sealed.wrapped_key[:_NONCE_BYTES], sealed.wrapped_key[_NONCE_BYTES:]
        try:
            return AESGCM(master).decrypt(nonce, wrapped, _wrap_context(sealed.key_id))
        except InvalidTag as error:
            raise InvariantViolationError("a stored data key failed its integrity check") from error


def _wrap_context(key_id: str) -> bytes:
    return f"research-data-key:{key_id}".encode()
