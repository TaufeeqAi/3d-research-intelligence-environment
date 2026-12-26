"""API tokens: how one is written, recognised and compared (ADR-035).

A token is ``riat_<lookup id>_<secret><checksum>``, letters and digits only:

* the prefix says what it is, to people and to programs that search for leaked secrets, and keeps
  it apart from the access tokens of an identity provider, which never start like this;
* the lookup id (16 characters) finds the record. It is not secret and is shown in lists;
* the secret has 43 random characters of 62, which is a little more than 256 bits;
* the checksum (6 characters) is a CRC-32 of everything before it. It is no protection: it lets a
  mistyped or cut token be refused without asking the database.

Only the SHA-256 of the whole token is stored. A slow password hash would add nothing: it makes
guessing expensive, and a random secret of 256 bits cannot be guessed at any speed.
"""

import hashlib
import hmac
import re
import secrets
import string
import zlib
from collections.abc import Collection
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum
from uuid import UUID

from app.domain.common.errors import InvalidInputError, UnauthenticatedError
from app.domain.identity.models import Principal
from app.domain.identity.policy import TOKEN_PERMISSIONS, Permission

PREFIX = "riat_"
LOOKUP_LENGTH = 16
SECRET_LENGTH = 43
CHECKSUM_LENGTH = 6
_ALPHABET = string.digits + string.ascii_uppercase + string.ascii_lowercase
_FORM = re.compile(
    rf"({PREFIX}([0-9A-Za-z]{{{LOOKUP_LENGTH}}})_[0-9A-Za-z]{{{SECRET_LENGTH}}})"
    rf"([0-9A-Za-z]{{{CHECKSUM_LENGTH}}})"
)

MAX_NAME_LENGTH = 80
# So that a script that creates tokens and forgets them does not go on for ever.
MAX_ACTIVE_TOKENS = 25
MAX_OVERLAP_HOURS = 7 * 24


class TokenRefusal(StrEnum):
    """Why a token that was presented is not accepted. Goes to the log; the caller learns only
    what the holder of the right secret may know."""

    MALFORMED = "malformed"
    UNKNOWN = "unknown"
    REVOKED = "revoked"
    EXPIRED = "expired"
    # The secret was replaced, and its overlap with the new one is over.
    ROTATED = "rotated"
    # The person or the tenant is suspended.
    INACTIVE = "inactive"
    # The person has no role in the token's organization any more.
    NO_ROLE = "no_role"
    # The organization does not allow API tokens.
    TURNED_OFF = "turned_off"
    # The one workspace the token is for is suspended or gone.
    WORKSPACE_CLOSED = "workspace_closed"


# A token that ended and is still used: somebody forgot a program, or found an old token. These
# are written to the audit trail, at most once an hour for each token.
AUDITED_REFUSALS = frozenset({TokenRefusal.REVOKED, TokenRefusal.EXPIRED, TokenRefusal.ROTATED})

_EXPLAINED = {
    TokenRefusal.REVOKED: "this API token was revoked",
    TokenRefusal.EXPIRED: "this API token has expired",
    TokenRefusal.ROTATED: "this API token was replaced by a new one",
    TokenRefusal.TURNED_OFF: "this organization does not allow API tokens",
}


class ApiTokenRefusedError(UnauthenticatedError):
    def __init__(self, refusal: TokenRefusal) -> None:
        super().__init__(_EXPLAINED.get(refusal, "the API token is not valid"))
        self.refusal = refusal


@dataclass(frozen=True, slots=True)
class PresentedToken:
    """A token somebody sent, reduced to what is needed to check it. The text is not kept."""

    lookup_id: str
    digest: str


@dataclass(frozen=True, slots=True)
class NewSecret:
    """A token that was just made. Its text is shown once and stored nowhere."""

    lookup_id: str
    digest: str
    text: str = field(repr=False)


def _random(length: int) -> str:
    return "".join(secrets.choice(_ALPHABET) for _ in range(length))


def _checksum(body: str) -> str:
    value, digits = zlib.crc32(body.encode()), ""
    for _ in range(CHECKSUM_LENGTH):
        value, digit = divmod(value, len(_ALPHABET))
        digits = _ALPHABET[digit] + digits
    return digits


def _digest(token: str) -> str:
    # Of the whole token, so a hash that is copied to another record does not open that one.
    return hashlib.sha256(token.encode()).hexdigest()


def new_lookup_id() -> str:
    return _random(LOOKUP_LENGTH)


def new_secret(lookup_id: str) -> NewSecret:
    body = f"{PREFIX}{lookup_id}_{_random(SECRET_LENGTH)}"
    text = body + _checksum(body)
    return NewSecret(lookup_id, _digest(text), text)


def is_api_token(credential: str) -> bool:
    """Whether this claims to be an API token. If so it is checked as one and as nothing else."""
    return credential.startswith(PREFIX)


def read_token(credential: str) -> PresentedToken:
    """Take a presented token apart. Raises when its form or checksum is wrong."""
    match = _FORM.fullmatch(credential)
    if match is None or match[3] != _checksum(match[1]):
        raise ApiTokenRefusedError(TokenRefusal.MALFORMED)
    return PresentedToken(match[2], _digest(credential))


@dataclass(frozen=True, slots=True)
class StoredToken:
    """What the database knows about a lookup id, before the secret was compared."""

    id: UUID
    tenant_id: UUID
    # Who a program with this token is. None when the person has no role there any more.
    principal: Principal | None
    # Why the token is no longer accepted, whatever secret is presented.
    refusal: TokenRefusal | None
    digest: str = field(repr=False)
    previous_digest: str | None = field(repr=False)
    # Whether the secret before the last rotation still works.
    previous_valid: bool
    # Whether the use of the token was written down within the last minute.
    use_is_noted: bool


def _same(presented: str, stored: str | None) -> bool:
    return stored is not None and hmac.compare_digest(presented, stored)


def check(presented: PresentedToken, stored: StoredToken) -> TokenRefusal | None:
    """Why the presented token is refused, or None when it is accepted. Both secrets are always
    compared, in constant time, and nothing about the token counts until one of them matched."""
    current = _same(presented.digest, stored.digest)
    previous = _same(presented.digest, stored.previous_digest)
    if not (current or previous):
        return TokenRefusal.UNKNOWN
    if stored.refusal is not None:
        return stored.refusal
    if stored.principal is None:
        return TokenRefusal.NO_ROLE
    return None if current or stored.previous_valid else TokenRefusal.ROTATED


class TokenState(StrEnum):
    ACTIVE = "active"
    EXPIRED = "expired"
    REVOKED = "revoked"


@dataclass(frozen=True, slots=True)
class ApiToken:
    """What people may know about a token. The hash of its secret is not part of it."""

    id: UUID
    tenant_id: UUID
    user_id: UUID
    # The person's display name, for lists of an organization.
    owner_name: str
    organization_id: UUID
    # None: every workspace of the organization the person may enter.
    workspace_id: UUID | None
    name: str
    lookup_id: str
    scopes: frozenset[Permission]
    created_at: datetime
    # When the present secret was made: at creation, or when the token was last rotated.
    secret_created_at: datetime
    expires_at: datetime
    # Until when the secret before the present one still works.
    previous_valid_until: datetime | None = None
    last_used_at: datetime | None = None
    revoked_at: datetime | None = None
    revoked_by: UUID | None = None

    def state(self, now: datetime) -> TokenState:
        if self.revoked_at is not None:
            return TokenState.REVOKED
        return TokenState.EXPIRED if self.expires_at <= now else TokenState.ACTIVE

    @property
    def shown_as(self) -> str:
        """The part of the token that is not secret, to match a token somebody found."""
        return f"{PREFIX}{self.lookup_id}"


def clean_name(name: str) -> str:
    cleaned = " ".join(name.split())
    if not cleaned:
        raise InvalidInputError("name must not be empty")
    if len(cleaned) > MAX_NAME_LENGTH:
        raise InvalidInputError(f"name must have at most {MAX_NAME_LENGTH} characters")
    return cleaned


def clean_scopes(
    scopes: Collection[Permission], held: Collection[Permission]
) -> frozenset[Permission]:
    """The scopes of a new token: at least one, only what a token may do at all, and only what
    its person may do now."""
    asked = frozenset(scopes)
    if not asked:
        raise InvalidInputError("choose at least one thing the token may do")
    if never := sorted(asked - TOKEN_PERMISSIONS):
        raise InvalidInputError(f"an API token can never have: {', '.join(never)}")
    if missing := sorted(asked - frozenset(held)):
        raise InvalidInputError(f"your role does not allow: {', '.join(missing)}")
    return asked
