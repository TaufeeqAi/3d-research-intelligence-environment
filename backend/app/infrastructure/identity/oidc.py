"""Bearer access tokens issued by an OpenID provider (ADR-029).

The provider is found through its discovery document, ``{issuer}/.well-known/
openid-configuration``. Its signing keys come from the ``jwks_uri`` named there and are cached:
they are fetched again when they are older than ``max_age_seconds``, or when a token names a
key that is not in the cache (the provider rotated its keys), at most once per
``refetch_after_seconds`` so that forged key ids cannot flood the provider.

A token is accepted only when it is signed with an asymmetric algorithm by one of those keys,
was issued by the configured provider for this API's audience, is within its validity period
(with a small clock tolerance), names a subject and does not say that it is another kind of
token. Tokens are never logged.
"""

import json
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Mapping
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlsplit

import jwt

from app.application.ports import VerifiedIdentity
from app.core.logging import get_logger
from app.core.redaction import describe_exception
from app.domain.common.errors import UnauthenticatedError, UnavailableError

logger = get_logger(__name__)

# Asymmetric signatures only. HMAC ("HS*") would let anyone holding the public key sign
# tokens if it were ever accepted; "none" is no signature at all.
ALLOWED_ALGORITHMS = frozenset(
    {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512", "EdDSA"}
)
REQUIRED_CLAIMS = ("exp", "iat", "iss", "aud", "sub")
# Key types that can verify an asymmetric signature. Symmetric ("oct") keys are ignored even
# when a provider publishes them.
SIGNING_KEY_TYPES = frozenset({"RSA", "EC", "OKP"})
# Real access tokens are a few kilobytes; anything far larger is refused before parsing.
MAX_TOKEN_LENGTH = 16 * 1024
MAX_SUBJECT_LENGTH = 255
# What the ``typ`` header of an access token may be (RFC 9068, RFC 7519). Other kinds of token
# name themselves there: "logout+jwt", "secevent+jwt".
ACCESS_TOKEN_TYPES = frozenset({"jwt", "at+jwt", "application/at+jwt"})
# Claims in which some providers name the kind of token, with what they put into an access
# token: Keycloak ("ID", "Refresh", "Logout", ... in others) and Amazon Cognito ("id").
KIND_CLAIMS = {"typ": "bearer", "token_use": "access"}
# Claims that only ID tokens (OpenID Connect Core 1.0, 3.1.3.6 and 3.3.2.11) and event tokens
# (RFC 8417) carry.
FOREIGN_CLAIMS = frozenset({"at_hash", "c_hash", "events"})

JsonFetcher = Callable[[str], Mapping[str, Any]]


class FetchError(Exception):
    """A provider document could not be fetched or was not a JSON object."""


def fetch_json(url: str, *, timeout: float = 10.0, max_bytes: int = 512 * 1024) -> dict[str, Any]:
    """GET a JSON object over HTTP(S) with a timeout and a size limit."""
    if urlsplit(url).scheme not in {"http", "https"}:
        raise FetchError(f"refusing to fetch {url!r}: only http and https are allowed")
    request = urllib.request.Request(  # noqa: S310 - the scheme is checked above
        url, headers={"Accept": "application/json", "User-Agent": "research-api"}
    )
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:  # noqa: S310
            body = response.read(max_bytes + 1)
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise FetchError(f"{url}: {error}") from error
    if len(body) > max_bytes:
        raise FetchError(f"{url}: the document is larger than {max_bytes} bytes")
    try:
        document = json.loads(body)
    except ValueError as error:
        raise FetchError(f"{url}: not JSON") from error
    if not isinstance(document, dict):
        raise FetchError(f"{url}: not a JSON object")
    return document


def _same_issuer(left: str, right: str) -> bool:
    return left.rstrip("/") == right.rstrip("/")


class ProviderKeys:
    """The provider's published signing keys, found through discovery and cached."""

    def __init__(
        self,
        issuer: str,
        *,
        fetch: JsonFetcher = fetch_json,
        clock: Callable[[], float] = time.monotonic,
        max_age_seconds: float = 600,
        refetch_after_seconds: float = 30,
    ) -> None:
        self._configured_issuer = issuer
        self._fetch = fetch
        self._clock = clock
        self._max_age = max_age_seconds
        self._refetch_after = refetch_after_seconds
        # Guards the cached state; never held during a network call.
        self._state = threading.Lock()
        # One fetch at a time. Requests that already have a usable key do not wait for it.
        self._fetching = threading.Lock()
        self._issuer: str | None = None
        self._keys: list[Mapping[str, Any]] | None = None
        self._loaded_at: float | None = None
        self._attempted_at: float | None = None

    @property
    def issuer(self) -> str:
        """The issuer exactly as the provider writes it in its tokens."""
        with self._state:
            issuer = self._issuer
        if issuer is None:
            self._reload(wait=True)
            with self._state:
                issuer = self._issuer
        if issuer is None:
            raise _unavailable()
        return issuer

    def find(self, key_id: str | None) -> Mapping[str, Any] | None:
        """The published key with this id, or the only published key when the token names
        none. None when no such key exists, even after one permitted re-fetch."""
        with self._state:
            loaded = self._keys is not None
            stale = self._loaded_at is None or self._clock() - self._loaded_at >= self._max_age
            key = self._lookup(key_id)
        if key is not None and not stale:
            return key
        # Without keys, or for a key id not seen yet (the provider may have rotated its keys),
        # wait for a fetch. With a usable but old key, refresh only if no other request is
        # already doing it, and keep using the cached key meanwhile.
        self._reload(wait=not loaded or key is None)
        with self._state:
            if self._keys is None:
                # Never loaded, and the last attempt failed moments ago.
                raise _unavailable()
            return self._lookup(key_id)

    def _may_fetch(self, now: float) -> bool:
        return self._attempted_at is None or now - self._attempted_at >= self._refetch_after

    def _lookup(self, key_id: str | None) -> Mapping[str, Any] | None:
        keys = self._keys or []
        if key_id is None:
            return keys[0] if len(keys) == 1 else None
        return next((key for key in keys if key.get("kid") == key_id), None)

    def _reload(self, *, wait: bool) -> None:
        """Fetch discovery and keys again, at most once per ``refetch_after_seconds``. Stale
        keys stay in use when the provider cannot be reached; with no keys at all, the API
        answers 503 rather than signing people out. The network call holds no lock that a
        request with a usable key waits on."""
        if not self._fetching.acquire(blocking=wait):
            return
        try:
            now = self._clock()
            with self._state:
                if not self._may_fetch(now):
                    return
                self._attempted_at = now
            try:
                issuer, keys = self._load()
            except (FetchError, ValueError) as error:
                logger.warning(
                    "auth.provider_keys_unavailable", error_type=describe_exception(error)
                )
                return
            with self._state:
                self._issuer = issuer
                self._keys = keys
                self._loaded_at = now
            logger.info("auth.provider_keys_loaded", keys=len(keys))
        finally:
            self._fetching.release()

    def _load(self) -> tuple[str, list[Mapping[str, Any]]]:
        base = self._configured_issuer.rstrip("/")
        discovery = self._fetch(f"{base}/.well-known/openid-configuration")
        issuer = discovery.get("issuer")
        if not isinstance(issuer, str) or not _same_issuer(issuer, base):
            raise ValueError(f"the provider says its issuer is {issuer!r}, not {base!r}")
        jwks_uri = discovery.get("jwks_uri")
        if not isinstance(jwks_uri, str):
            raise ValueError("the discovery document names no jwks_uri")
        scheme = urlsplit(jwks_uri).scheme
        # Plain http is accepted only from a provider that is itself on plain http, which the
        # settings allow for local work and tests alone.
        if scheme != "https" and not (scheme == "http" and base.startswith("http://")):
            raise ValueError(f"the jwks_uri {jwks_uri!r} is not https")
        document = self._fetch(jwks_uri)
        published = document.get("keys")
        if not isinstance(published, list):
            raise ValueError("the key set has no keys list")
        keys = [
            key
            for key in published
            if isinstance(key, Mapping)
            and key.get("kty") in SIGNING_KEY_TYPES
            and key.get("use", "sig") == "sig"
        ]
        return issuer, keys


class OidcAccessTokenVerifier:
    """Checks bearer access tokens against the provider's keys and this API's audience."""

    def __init__(self, keys: ProviderKeys, *, audience: str, clock_skew_seconds: int) -> None:
        self._keys = keys
        self._audience = audience
        self._skew = clock_skew_seconds

    def verify(self, token: str) -> VerifiedIdentity:
        if not token or len(token) > MAX_TOKEN_LENGTH:
            raise _refused("malformed")
        try:
            header = jwt.get_unverified_header(token)
        except jwt.InvalidTokenError:
            raise _refused("malformed") from None
        algorithm = header.get("alg")
        if not isinstance(algorithm, str) or algorithm not in ALLOWED_ALGORITHMS:
            raise _refused("algorithm_not_allowed", algorithm=str(algorithm))
        key_id = header.get("kid")
        if key_id is not None and not isinstance(key_id, str):
            raise _refused("malformed")

        published = self._keys.find(key_id)
        if published is None:
            raise _refused("unknown_key", kid=key_id)
        declared = published.get("alg")
        if declared is not None and declared != algorithm:
            raise _refused("algorithm_mismatch", algorithm=algorithm)
        try:
            key = jwt.PyJWK(dict(published), algorithm=algorithm)
        except jwt.PyJWKError, jwt.InvalidKeyError, ValueError, TypeError:
            raise _refused("unusable_key", kid=key_id) from None

        try:
            claims = jwt.decode(
                token,
                key=key,
                algorithms=[algorithm],
                audience=self._audience,
                issuer=self._keys.issuer,
                leeway=self._skew,
                options={
                    "require": list(REQUIRED_CLAIMS),
                    "enforce_minimum_key_length": True,
                },
            )
        except jwt.ExpiredSignatureError:
            logger.info("auth.token_refused", reason="expired")
            raise UnauthenticatedError("the access token has expired") from None
        except jwt.ImmatureSignatureError:
            raise _refused("not_yet_valid") from None
        except jwt.InvalidAudienceError:
            raise _refused("wrong_audience") from None
        except jwt.InvalidIssuerError:
            raise _refused("wrong_issuer") from None
        except jwt.MissingRequiredClaimError as error:
            raise _refused("missing_claim", claim=error.claim) from None
        except jwt.InvalidKeyError:
            # For example an RSA key shorter than 2048 bits.
            raise _refused("weak_key", kid=key_id) from None
        except jwt.PyJWTError as error:
            raise _refused("invalid", error_type=type(error).__name__) from None

        other_kind = _other_kind(header, claims)
        if other_kind is not None:
            raise _refused("not_an_access_token", because=other_kind)
        subject = claims.get("sub")
        if not isinstance(subject, str) or not subject or len(subject) > MAX_SUBJECT_LENGTH:
            raise _refused("bad_subject")
        return VerifiedIdentity(
            issuer=claims["iss"],
            subject=subject,
            session_started_at=_session_start(claims),
            email=_text(claims.get("email")),
            name=_text(claims.get("name")),
        )


def _other_kind(header: Mapping[str, Any], claims: Mapping[str, Any]) -> str | None:
    """Why this is not an access token, or None.

    A provider signs its ID tokens with the same keys, for the same person. They are kept in
    browsers and passed around as proof of who signed in, not of what a client may do. The
    audience keeps them out as long as the provider does not add this API to it; a provider
    set up to do that by mistake must not turn every ID token into a key to the API.
    """
    kind = header.get("typ")
    if kind is not None and str(kind).lower() not in ACCESS_TOKEN_TYPES:
        return "typ header"
    for claim, expected in KIND_CLAIMS.items():
        if claim in claims and str(claims[claim]).lower() != expected:
            return claim
    return next((claim for claim in sorted(FOREIGN_CLAIMS) if claim in claims), None)


def _session_start(claims: Mapping[str, Any]) -> datetime:
    """When the person signed in, or the closest the token tells.

    A provider that sends ``auth_time`` keeps it when a session is renewed, so a refresh token
    that was issued before the sessions were ended does not lead around that. Without it only
    the issue time is known, and a renewed token looks like a new sign-in. Some providers send
    0 when they do not know the time.
    """
    times = [claims["iat"]]
    authenticated = claims.get("auth_time")
    if authenticated:
        times.append(authenticated)
    try:
        return datetime.fromtimestamp(min(float(value) for value in times), UTC)
    except TypeError, ValueError, OverflowError, OSError:
        raise _refused("bad_time") from None


def _unavailable() -> UnavailableError:
    return UnavailableError("the identity provider's signing keys could not be loaded")


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def _refused(reason: str, **context: object) -> UnauthenticatedError:
    logger.info("auth.token_refused", reason=reason, **context)
    return UnauthenticatedError("the access token is not valid")
