import hashlib

import pytest

from app.domain.common.errors import InvalidInputError
from app.domain.common.text import content_hash, normalize_text, require_sha256


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        # NFKC folds ligatures and full-width characters.
        ("ﬁne-tuned on Ｋinetics", "fine-tuned on Kinetics"),
        # Soft hyphens disappear.
        ("pre\u00addiction", "prediction"),
        # A word broken across a line is joined when a lowercase letter follows.
        ("auto-\nregressive roll-\n  outs", "autoregressive rollouts"),
        # ...but a hyphen followed by an uppercase letter is kept.
        ("BAIR-\nRobot", "BAIR- Robot"),
        # Typographic quotes become straight quotes.
        ("\u201cworld model\u201d and \u2018latent\u2019", "\"world model\" and 'latent'"),
        # Dashes and the minus sign become a hyphen.
        ("2\u201328 frames, \u22120.5, long\u2014range", "2-28 frames, -0.5, long-range"),
        # Whitespace runs collapse; the ends are trimmed.
        ("  FVD \t of\n\n87.5\u00a0on BAIR ", "FVD of 87.5 on BAIR"),
    ],
)
def test_normalization_follows_the_evidence_policy(raw: str, expected: str) -> None:
    assert normalize_text(raw) == expected


def test_case_is_never_folded() -> None:
    assert normalize_text("DreamerV3 vs dreamerv3") == "DreamerV3 vs dreamerv3"


def test_normalization_is_idempotent() -> None:
    once = normalize_text("\u201cauto-\nregressive\u201d  \u2212 1")
    assert normalize_text(once) == once


def test_numbers_are_left_exactly_as_printed() -> None:
    assert normalize_text("0.90 vs 0.9 and 1,024") == "0.90 vs 0.9 and 1,024"


def test_nul_characters_are_rejected() -> None:
    with pytest.raises(InvalidInputError):
        normalize_text("bad\x00text")


def test_content_hash_is_sha256_of_the_utf8_text() -> None:
    assert content_hash("FVD of 87.5") == hashlib.sha256(b"FVD of 87.5").hexdigest()
    assert content_hash("é") == hashlib.sha256("é".encode()).hexdigest()


def test_sha256_values_are_validated_and_lowercased() -> None:
    assert require_sha256("AB" * 32, "sha256") == "ab" * 32
    with pytest.raises(InvalidInputError, match="sha256"):
        require_sha256("abc", "sha256")
