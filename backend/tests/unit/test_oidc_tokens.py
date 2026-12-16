"""Bearer access tokens in RESEARCH_AUTH_MODE=oidc (ADR-029): what is accepted, what is refused,
and how the provider's keys are found, cached and rotated."""

import base64
import json
import threading
import time
from collections.abc import Iterator, Mapping
from typing import Any, cast
from uuid import UUID

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.application.identity.service import IdentityService
from app.application.ports import UnitOfWorkFactory, VerifiedIdentity
from app.application.system.readiness import ReadinessService
from app.core.config import Settings
from app.domain.common.errors import UnauthenticatedError, UnavailableError
from app.domain.identity.models import Principal
from app.domain.vocabulary import Role
from app.infrastructure.identity.oidc import ProviderKeys
from app.main import create_app
from tests.conftest import StubProbe
from tests.support.oidc import (
    AUDIENCE,
    ISSUER,
    FakeClock,
    FakeProvider,
    SigningKey,
    ec_key,
    hmac_token,
    rsa_key,
    standard_claims,
    unsigned_token,
    verifier_for,
)


@pytest.fixture(scope="module")
def first_key() -> SigningKey:
    return rsa_key("key-1")


@pytest.fixture
def provider(first_key: SigningKey) -> FakeProvider:
    return FakeProvider(keys=[first_key])


def refused(provider: FakeProvider, token: str, match: str = "not valid") -> None:
    with pytest.raises(UnauthenticatedError, match=match):
        verifier_for(provider).verify(token)


# ---------------------------------------------------------------- accepted


def test_a_valid_token_names_its_issuer_and_subject(provider: FakeProvider) -> None:
    identity = verifier_for(provider).verify(provider.token("alice"))

    assert identity == VerifiedIdentity(
        issuer=ISSUER, subject="alice", email="alice@example.test", name="Alice Researcher"
    )


def test_elliptic_curve_signatures_are_accepted() -> None:
    provider = FakeProvider(keys=[ec_key("ec-1")])

    assert verifier_for(provider).verify(provider.token("bob")).subject == "bob"


def test_an_audience_list_that_includes_the_api_is_accepted(provider: FakeProvider) -> None:
    token = provider.token(aud=["account", AUDIENCE])

    assert verifier_for(provider).verify(token).subject == "alice"


def test_small_clock_differences_are_tolerated(provider: FakeProvider) -> None:
    # Expired 30 seconds ago, inside the 60 second tolerance.
    token = provider.token(issued_offset=-330, lifetime=300)

    assert verifier_for(provider, skew=60).verify(token).subject == "alice"


def test_a_token_without_a_key_id_uses_the_only_published_key(provider: FakeProvider) -> None:
    token = provider.token(headers={"kid": None})

    assert verifier_for(provider).verify(token).subject == "alice"


# ---------------------------------------------------------------- refused


def test_an_expired_token_is_refused_and_says_so(provider: FakeProvider) -> None:
    refused(provider, provider.token(issued_offset=-1000, lifetime=300), match="expired")


def test_a_token_that_is_not_yet_valid_is_refused(provider: FakeProvider) -> None:
    now = standard_claims()["iat"]
    refused(provider, provider.token(nbf=now + 600))


def test_a_token_issued_in_the_future_is_refused(provider: FakeProvider) -> None:
    refused(provider, provider.token(issued_offset=600))


def test_a_token_from_another_issuer_is_refused(provider: FakeProvider) -> None:
    refused(provider, provider.token(iss="https://evil.example.test/realms/research"))


def test_a_token_for_another_audience_is_refused(provider: FakeProvider) -> None:
    # An ID token names the client as its audience; it must not pass as an access token.
    refused(provider, provider.token(aud="research-web"))


def test_an_unsigned_token_is_refused(provider: FakeProvider) -> None:
    refused(provider, unsigned_token(standard_claims(), kid="key-1"))


def test_a_token_signed_with_the_public_key_as_an_hmac_secret_is_refused(
    provider: FakeProvider, first_key: SigningKey
) -> None:
    refused(provider, hmac_token(standard_claims(), first_key.public_pem(), kid="key-1"))


def test_a_token_signed_by_another_key_under_a_published_key_id_is_refused(
    provider: FakeProvider,
) -> None:
    forger = rsa_key("key-1")  # same key id as the published key, different private key

    refused(provider, provider.token(key=forger))


def test_a_token_whose_algorithm_differs_from_the_published_key_is_refused(
    provider: FakeProvider, first_key: SigningKey
) -> None:
    # The key is published for RS256; the token claims RS512, signed with the same RSA key.
    impostor = SigningKey("key-1", "RS512", first_key.private)
    refused(provider, provider.token(key=impostor))


@pytest.mark.parametrize("claim", ["sub", "exp", "iat", "aud", "iss"])
def test_a_token_without_a_required_claim_is_refused(provider: FakeProvider, claim: str) -> None:
    refused(provider, provider.token(without=[claim]))


def test_an_empty_subject_is_refused(provider: FakeProvider) -> None:
    refused(provider, provider.token(""))


@pytest.mark.parametrize("algorithm", [["RS256"], {"name": "RS256"}, 256, None])
def test_an_algorithm_that_is_not_a_name_is_refused(
    provider: FakeProvider, algorithm: object
) -> None:
    header, payload, signature = provider.token().split(".")
    forged = json.loads(base64.urlsafe_b64decode(header + "=" * (-len(header) % 4)))
    forged["alg"] = algorithm
    encoded = base64.urlsafe_b64encode(json.dumps(forged).encode()).rstrip(b"=").decode()

    refused(provider, f"{encoded}.{payload}.{signature}")


def test_garbage_and_oversized_tokens_are_refused(provider: FakeProvider) -> None:
    refused(provider, "not-a-token")
    refused(provider, "a" * 20_000)
    refused(provider, "")


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_a_short_rsa_key_is_refused() -> None:
    provider = FakeProvider(keys=[rsa_key("weak", bits=1024)])

    refused(provider, provider.token())


def test_symmetric_keys_in_the_key_set_are_ignored(first_key: SigningKey) -> None:
    provider = FakeProvider(
        keys=[first_key],
        extra_keys=[{"kty": "oct", "kid": "shared", "k": "c2VjcmV0", "alg": "HS256"}],
    )
    keys = ProviderKeys(provider.issuer, fetch=provider.fetch, clock=FakeClock())

    assert keys.find("shared") is None
    assert keys.find("key-1") is not None
    refused(provider, hmac_token(standard_claims(), b"secret", kid="shared"))


def test_without_a_key_id_several_published_keys_are_ambiguous(first_key: SigningKey) -> None:
    provider = FakeProvider(keys=[first_key, rsa_key("key-2")])

    refused(provider, provider.token(headers={"kid": None}))


# ---------------------------------------------------------------- keys


def test_keys_are_fetched_once_and_cached(provider: FakeProvider) -> None:
    verifier = verifier_for(provider)
    for _ in range(3):
        verifier.verify(provider.token())

    assert provider.key_fetches == 1


def test_an_unknown_key_id_is_looked_up_once_then_refused(provider: FakeProvider) -> None:
    clock = FakeClock()
    verifier = verifier_for(provider, clock)
    verifier.verify(provider.token())
    stranger = rsa_key("not-published")

    clock.now += 60
    with pytest.raises(UnauthenticatedError):
        verifier.verify(provider.token(key=stranger))
    assert provider.key_fetches == 2

    # Forged key ids cannot make the API hammer the provider: no new fetch for 30 seconds.
    clock.now += 5
    with pytest.raises(UnauthenticatedError):
        verifier.verify(provider.token(key=stranger))
    assert provider.key_fetches == 2


def test_a_rotated_key_is_picked_up(provider: FakeProvider, first_key: SigningKey) -> None:
    clock = FakeClock()
    verifier = verifier_for(provider, clock)
    verifier.verify(provider.token())

    rotated = rsa_key("key-2")
    provider.keys = [first_key, rotated]
    clock.now += 31

    assert verifier.verify(provider.token("carol", key=rotated)).subject == "carol"


def test_keys_are_refreshed_when_they_grow_old(provider: FakeProvider) -> None:
    clock = FakeClock()
    verifier = verifier_for(provider, clock)
    verifier.verify(provider.token())

    clock.now += 601
    verifier.verify(provider.token())

    assert provider.key_fetches == 2


def test_cached_keys_keep_working_while_the_provider_is_down(provider: FakeProvider) -> None:
    clock = FakeClock()
    verifier = verifier_for(provider, clock)
    verifier.verify(provider.token())

    provider.down = True
    clock.now += 601

    assert verifier.verify(provider.token()).subject == "alice"


def test_a_provider_that_cannot_be_reached_makes_the_api_unavailable(
    provider: FakeProvider,
) -> None:
    provider.down = True
    clock = FakeClock()
    verifier = verifier_for(provider, clock)

    with pytest.raises(UnavailableError):
        verifier.verify(provider.token())
    # Asked again moments later: still unavailable, without another request.
    requests = len(provider.requests)
    with pytest.raises(UnavailableError):
        verifier.verify(provider.token())
    assert len(provider.requests) == requests


def test_a_slow_key_refresh_does_not_hold_up_requests_with_a_cached_key(
    provider: FakeProvider,
) -> None:
    clock = FakeClock()
    keys = ProviderKeys(provider.issuer, fetch=provider.fetch, clock=clock)
    assert keys.find("key-1") is not None
    started = threading.Event()
    release = threading.Event()

    def slow_fetch(url: str) -> Mapping[str, Any]:
        started.set()
        release.wait(5)
        return provider.fetch(url)

    keys._fetch = slow_fetch
    clock.now += 601  # the cached keys are old: the next lookup refreshes them
    refresher = threading.Thread(target=keys.find, args=("key-1",))
    refresher.start()
    assert started.wait(5)

    # While that refresh waits on the provider, another request is served from the cache.
    began = time.monotonic()
    assert keys.find("key-1") is not None
    assert time.monotonic() - began < 1

    release.set()
    refresher.join(5)
    assert not refresher.is_alive()


def test_a_provider_that_claims_another_issuer_is_not_trusted(provider: FakeProvider) -> None:
    provider.discovered_issuer = "https://evil.example.test/realms/research"

    with pytest.raises(UnavailableError):
        verifier_for(provider).verify(provider.token())


def test_keys_must_come_over_https_from_an_https_provider(provider: FakeProvider) -> None:
    provider.jwks_uri = "http://login.example.test/realms/research/protocol/openid-connect/certs"

    with pytest.raises(UnavailableError):
        verifier_for(provider).verify(provider.token())


# ---------------------------------------------------------------- the API in oidc mode


SUBJECT_ID = UUID("019b0000-0000-7000-8000-0000000000aa")
TENANT_ID = UUID("019b0000-0000-7000-8000-0000000000bb")
ORGANIZATION_ID = UUID("019b0000-0000-7000-8000-0000000000cc")


class Directory:
    """Registered identities: only (ISSUER, "alice") is a user."""

    def resolve(self, issuer: str, subject: str) -> Principal | None:
        if (issuer, subject) != (ISSUER, "alice"):
            return None
        return Principal(
            user_id=SUBJECT_ID,
            tenant_id=TENANT_ID,
            display_name="Alice Researcher",
            roles={ORGANIZATION_ID: Role.RESEARCHER},
        )


class Identity(IdentityService):
    def organization_names(self, principal: Principal) -> dict[UUID, str]:
        return {ORGANIZATION_ID: "Vision Lab"}


@pytest.fixture
def oidc_app(provider: FakeProvider) -> FastAPI:
    settings = Settings(
        _env_file=None,
        environment="test",
        log_level="INFO",
        auth_mode="oidc",
        oidc_issuer=ISSUER,
        oidc_audience=AUDIENCE,
        oidc_web_client_id="research-web",
        vector_backend="memory",
    )
    app = create_app(settings)
    app.state.readiness = ReadinessService([StubProbe("database", healthy=True)])
    app.state.identity = Identity(
        Directory(), cast(UnitOfWorkFactory, None), tokens=verifier_for(provider)
    )
    return app


@pytest.fixture
def oidc_client(oidc_app: FastAPI) -> Iterator[TestClient]:
    with TestClient(oidc_app) as client:
        yield client


def test_the_api_signs_in_the_user_a_token_names(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    response = oidc_client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {provider.token('alice')}"}
    )

    assert response.status_code == 200
    me = response.json()
    assert me["user_id"] == str(SUBJECT_ID)
    assert me["tenant_id"] == str(TENANT_ID)
    assert me["roles"][0]["organization_name"] == "Vision Lab"


def test_a_request_without_a_token_is_challenged(oidc_client: TestClient) -> None:
    response = oidc_client.get("/api/v1/me")

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == 'Bearer realm="research-api"'
    assert response.json()["code"] == "unauthenticated"


def test_a_refused_token_is_challenged_as_invalid(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    expired = provider.token(issued_offset=-1000)
    response = oidc_client.get("/api/v1/me", headers={"Authorization": f"Bearer {expired}"})

    assert response.status_code == 401
    assert response.headers["www-authenticate"] == (
        'Bearer realm="research-api", error="invalid_token"'
    )
    assert response.json()["detail"] == "the access token has expired"


def test_a_valid_token_for_an_unregistered_identity_is_refused(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    response = oidc_client.get(
        "/api/v1/me", headers={"Authorization": f"Bearer {provider.token('mallory')}"}
    )

    assert response.status_code == 401
    assert "invalid_token" in response.headers["www-authenticate"]
    assert response.json()["detail"] == "this identity is not registered or is not active"


def test_the_development_header_is_ignored_in_oidc_mode(oidc_client: TestClient) -> None:
    response = oidc_client.get("/api/v1/me", headers={"X-Dev-Subject": "alice"})

    assert response.status_code == 401


def test_an_unreachable_provider_answers_503_not_401(
    oidc_client: TestClient, provider: FakeProvider
) -> None:
    token = provider.token()
    provider.down = True

    response = oidc_client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 503


def test_tokens_are_not_written_to_the_log(
    capsys: pytest.CaptureFixture[str], provider: FakeProvider, oidc_client: TestClient
) -> None:
    # capsys comes first, so the app's log handler writes into it.
    token = provider.token(issued_offset=-1000)
    oidc_client.get("/api/v1/me", headers={"Authorization": f"Bearer {token}"})

    output = "".join(capsys.readouterr())
    assert "auth.token_refused" in output
    assert token not in output
    assert token.split(".")[2] not in output


def test_bearer_tokens_are_ignored_in_development_mode(client: TestClient) -> None:
    response = client.get("/api/v1/me", headers={"Authorization": "Bearer anything"})

    assert response.status_code == 401
    assert "www-authenticate" not in response.headers


def test_the_contract_documents_both_ways_to_sign_in(client: TestClient) -> None:
    document = client.get("/api/v1/openapi.json").json()
    schemes = document["components"]["securitySchemes"]

    assert schemes["OidcAccessToken"] == {
        "type": "http",
        "scheme": "bearer",
        "description": "An access token issued by the server's OpenID provider (GET /api/v1/meta).",
    }
    assert schemes["DevelopmentIdentity"]["in"] == "header"
    me = document["paths"]["/api/v1/me"]["get"]
    assert {"OidcAccessToken": []} in me["security"]
    assert {"DevelopmentIdentity": []} in me["security"]
