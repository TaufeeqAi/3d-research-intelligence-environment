"""Envelope encryption of stored provider keys (ADR-027)."""

import base64
import os
from dataclasses import replace
from uuid import uuid4

import pytest

from app.domain.ai.models import SealedSecret, secret_context
from app.domain.common.errors import InvariantViolationError, UnavailableError
from app.infrastructure.secrets.cipher import (
    EnvelopeCipher,
    generate_master_key,
    master_key_id,
    parse_master_key,
)

KEY = "sk-test-0123456789abcdef"  # gitleaks:allow (a fake key)


def _context() -> bytes:
    return secret_context(uuid4(), uuid4(), uuid4())


def test_a_sealed_key_opens_with_its_context_and_holds_no_plain_text() -> None:
    cipher = EnvelopeCipher(os.urandom(32))
    context = _context()
    sealed = cipher.seal(KEY, context)
    assert cipher.open(sealed, context) == KEY
    assert KEY.encode() not in sealed.ciphertext + sealed.wrapped_key
    assert sealed.key_id == cipher.current_key_id
    # Each key gets its own data key and nonce.
    again = cipher.seal(KEY, context)
    assert again.ciphertext != sealed.ciphertext
    assert again.wrapped_key != sealed.wrapped_key


def test_a_sealed_key_copied_to_another_credential_does_not_open() -> None:
    cipher = EnvelopeCipher(os.urandom(32))
    sealed = cipher.seal(KEY, _context())
    with pytest.raises(InvariantViolationError):
        cipher.open(sealed, _context())


def test_an_altered_sealed_key_does_not_open() -> None:
    cipher = EnvelopeCipher(os.urandom(32))
    context = _context()
    sealed = cipher.seal(KEY, context)
    flipped = bytes([sealed.ciphertext[0] ^ 1]) + sealed.ciphertext[1:]
    with pytest.raises(InvariantViolationError):
        cipher.open(replace(sealed, ciphertext=flipped), context)
    wrapped = sealed.wrapped_key[:-1] + bytes([sealed.wrapped_key[-1] ^ 1])
    with pytest.raises(InvariantViolationError):
        cipher.open(replace(sealed, wrapped_key=wrapped), context)


def test_without_a_master_key_nothing_is_sealed_or_opened() -> None:
    sealed = EnvelopeCipher(os.urandom(32)).seal(KEY, b"c")
    empty = EnvelopeCipher(None)
    assert empty.ready is False
    with pytest.raises(UnavailableError):
        empty.seal(KEY, b"c")
    with pytest.raises(UnavailableError):
        empty.open(sealed, b"c")


def test_another_master_key_cannot_open_and_says_which_one_is_missing() -> None:
    sealed = EnvelopeCipher(os.urandom(32)).seal(KEY, b"c")
    with pytest.raises(UnavailableError) as raised:
        EnvelopeCipher(os.urandom(32)).open(sealed, b"c")
    assert sealed.key_id in raised.value.detail


def test_rotation_rewraps_the_data_key_and_leaves_the_encrypted_key_alone() -> None:
    old, new = os.urandom(32), os.urandom(32)
    context = _context()
    sealed = EnvelopeCipher(old).seal(KEY, context)
    rotated = EnvelopeCipher(new, previous=[old])
    assert rotated.open(sealed, context) == KEY
    assert rotated.needs_rewrap(sealed)
    moved = rotated.rewrap(sealed)
    assert isinstance(moved, SealedSecret)
    assert (moved.ciphertext, moved.nonce) == (sealed.ciphertext, sealed.nonce)
    assert moved.key_id == master_key_id(new)
    assert not rotated.needs_rewrap(moved)
    # Once every key is re-wrapped, the old master key can be dropped.
    assert EnvelopeCipher(new).open(moved, context) == KEY


def test_master_keys_are_read_from_configuration() -> None:
    generated = generate_master_key()
    assert len(parse_master_key(generated)) == 32
    url_safe = base64.urlsafe_b64encode(os.urandom(32)).decode()
    assert len(parse_master_key(url_safe)) == 32
    for bad in ("not base64!", base64.b64encode(os.urandom(16)).decode()):
        with pytest.raises(ValueError, match="master key"):
            parse_master_key(bad)
    current, old = generate_master_key(), generate_master_key()
    cipher = EnvelopeCipher.from_config(current, f" {old} ,")
    assert cipher.current_key_id == master_key_id(parse_master_key(current))
    assert EnvelopeCipher.from_config(None).ready is False
