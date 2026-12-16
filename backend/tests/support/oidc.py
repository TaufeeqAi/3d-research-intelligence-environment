"""A stand-in for an OpenID provider: signing keys, its discovery and key documents, and tokens
signed the way a real provider signs them. No request leaves the machine."""

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

import jwt
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec, rsa

from app.infrastructure.identity.oidc import FetchError, OidcAccessTokenVerifier, ProviderKeys

ISSUER = "https://login.example.test/realms/research"
AUDIENCE = "research-api"


@dataclass
class SigningKey:
    kid: str
    algorithm: str
    private: rsa.RSAPrivateKey | ec.EllipticCurvePrivateKey

    def jwk(self) -> dict[str, Any]:
        public = self.private.public_key()
        if isinstance(public, ec.EllipticCurvePublicKey):
            data = json.loads(jwt.algorithms.ECAlgorithm.to_jwk(public))
        else:
            data = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(public))
        return {**data, "kid": self.kid, "use": "sig", "alg": self.algorithm}

    def public_pem(self) -> bytes:
        return self.private.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )


def rsa_key(kid: str, algorithm: str = "RS256", bits: int = 2048) -> SigningKey:
    return SigningKey(
        kid, algorithm, rsa.generate_private_key(public_exponent=65537, key_size=bits)
    )


def ec_key(kid: str) -> SigningKey:
    return SigningKey(kid, "ES256", ec.generate_private_key(ec.SECP256R1()))


@dataclass
class FakeProvider:
    """Serves discovery and keys through ``fetch`` and records each request."""

    issuer: str = ISSUER
    keys: list[SigningKey] = field(default_factory=list)
    discovered_issuer: str | None = None
    jwks_uri: str | None = None
    extra_keys: list[dict[str, Any]] = field(default_factory=list)
    down: bool = False
    requests: list[str] = field(default_factory=list)

    @property
    def key_fetches(self) -> int:
        return sum(1 for url in self.requests if url.endswith("/certs"))

    def fetch(self, url: str) -> Mapping[str, Any]:
        self.requests.append(url)
        if self.down:
            raise FetchError(f"{url}: connection refused")
        if url == f"{self.issuer}/.well-known/openid-configuration":
            return {
                "issuer": self.discovered_issuer or self.issuer,
                "jwks_uri": self.jwks_uri or f"{self.issuer}/protocol/openid-connect/certs",
            }
        if url == (self.jwks_uri or f"{self.issuer}/protocol/openid-connect/certs"):
            return {"keys": [key.jwk() for key in self.keys] + self.extra_keys}
        raise FetchError(f"{url}: not found")

    def token(
        self,
        subject: str | None = "alice",
        *,
        key: SigningKey | None = None,
        headers: Mapping[str, Any] | None = None,
        lifetime: int = 300,
        issued_offset: int = 0,
        without: Sequence[str] = (),
        **claims: Any,
    ) -> str:
        signer = key or self.keys[0]
        now = int(time.time()) + issued_offset
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "aud": AUDIENCE,
            "iat": now,
            "exp": now + lifetime,
            "email": "alice@example.test",
            "name": "Alice Researcher",
        }
        if subject is not None:
            payload["sub"] = subject
        payload.update(claims)
        for name in without:
            payload.pop(name, None)
        header = {"kid": signer.kid, **(headers or {})}
        header = {name: value for name, value in header.items() if value is not None}
        return jwt.encode(payload, signer.private, algorithm=signer.algorithm, headers=header)


class FakeClock:
    def __init__(self) -> None:
        self.now = 1_000.0

    def __call__(self) -> float:
        return self.now


def verifier_for(
    provider: FakeProvider, clock: FakeClock | None = None, skew: int = 60
) -> OidcAccessTokenVerifier:
    keys = ProviderKeys(provider.issuer, fetch=provider.fetch, clock=clock or FakeClock())
    return OidcAccessTokenVerifier(keys, audience=AUDIENCE, clock_skew_seconds=skew)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def unsigned_token(claims: Mapping[str, Any], kid: str) -> str:
    """A token with ``alg: none`` and no signature."""
    header = _b64(json.dumps({"alg": "none", "typ": "JWT", "kid": kid}).encode())
    return f"{header}.{_b64(json.dumps(dict(claims)).encode())}."


def hmac_token(claims: Mapping[str, Any], secret: bytes, kid: str) -> str:
    """A token signed with HS256 using ``secret`` (the classic public-key-as-secret attack)."""
    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT", "kid": kid}).encode())
    body = _b64(json.dumps(dict(claims)).encode())
    signature = hmac.new(secret, f"{header}.{body}".encode(), hashlib.sha256).digest()
    return f"{header}.{body}.{_b64(signature)}"


def standard_claims(subject: str = "alice") -> dict[str, Any]:
    now = int(time.time())
    return {"iss": ISSUER, "aud": AUDIENCE, "iat": now, "exp": now + 300, "sub": subject}
