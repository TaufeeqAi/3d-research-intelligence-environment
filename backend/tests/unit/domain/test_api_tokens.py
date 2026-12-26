"""API tokens (ADR-035): their form, how they are compared, and what they can never do."""

import re
import string
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest

from app.domain.common.errors import InvalidInputError, PermissionDeniedError
from app.domain.identity import tokens
from app.domain.identity.models import Principal, TokenGrant
from app.domain.identity.policy import (
    ROLE_PERMISSIONS,
    TOKEN_PERMISSIONS,
    Permission,
    authorize,
    is_allowed,
    permissions_in,
    require_person,
)
from app.domain.identity.tokens import (
    ApiToken,
    ApiTokenRefusedError,
    StoredToken,
    TokenRefusal,
    TokenState,
    check,
    clean_name,
    clean_scopes,
    is_api_token,
    new_lookup_id,
    new_secret,
    read_token,
)
from app.domain.vocabulary import Role

ORGANIZATION = uuid4()
ALL_SCOPES = frozenset(Permission)


def program(
    role: Role, scopes: frozenset[Permission] = ALL_SCOPES, workspace_id: UUID | None = None
) -> Principal:
    grant = TokenGrant(uuid4(), scopes, workspace_id)
    return Principal(uuid4(), uuid4(), "Test User", {ORGANIZATION: role}, token=grant)


# ------------------------------------------------------------------------------------- form
def test_a_token_has_the_documented_form() -> None:
    secret = new_secret(new_lookup_id())

    assert re.fullmatch(r"riat_[0-9A-Za-z]{16}_[0-9A-Za-z]{49}", secret.text)
    assert is_api_token(secret.text)
    # 43 characters of 62 are more than 256 bits.
    assert 62**tokens.SECRET_LENGTH > 2**256


def test_no_two_tokens_share_a_secret_or_a_lookup_id() -> None:
    made = [new_secret(new_lookup_id()) for _ in range(500)]

    assert len({secret.lookup_id for secret in made}) == 500
    assert len({secret.text.split("_")[2] for secret in made}) == 500
    used = set("".join(secret.text.removeprefix("riat_") for secret in made)) - {"_"}
    assert used == set(string.ascii_letters + string.digits)


def test_reading_a_token_gives_its_lookup_id_and_the_stored_digest() -> None:
    secret = new_secret("0123456789abcDEF")

    presented = read_token(secret.text)

    assert (presented.lookup_id, presented.digest) == ("0123456789abcDEF", secret.digest)


def test_every_mistyped_character_is_noticed_without_a_lookup() -> None:
    text = new_secret(new_lookup_id()).text
    for position in range(len("riat_"), len(text)):
        wrong = "x" if text[position] != "x" else "y"
        with pytest.raises(ApiTokenRefusedError) as refused:
            read_token(text[:position] + wrong + text[position + 1 :])
        assert refused.value.refusal is TokenRefusal.MALFORMED


@pytest.mark.parametrize(
    "change",
    [
        lambda text: text[:-1],
        lambda text: text + "a",
        lambda text: text + "\n",
        lambda text: " " + text,
        lambda text: text.upper(),
        lambda text: text.replace("riat_", "riat-"),
        lambda text: "riat_",
        lambda text: "riat_" + "a" * 5000,
        lambda text: text.replace("_", "é"),
    ],
)
def test_anything_else_is_no_token(change: object) -> None:
    text = new_secret(new_lookup_id()).text
    with pytest.raises(ApiTokenRefusedError):
        read_token(change(text))  # type: ignore[operator]


def test_the_secret_does_not_show_when_a_value_is_printed() -> None:
    secret = new_secret(new_lookup_id())
    stored = stored_token(secret.digest)

    assert secret.text not in repr(secret)
    assert secret.digest not in repr(stored)


# ------------------------------------------------------------------------------- comparison
def stored_token(
    digest: str,
    previous: str | None = None,
    *,
    previous_valid: bool = False,
    refusal: TokenRefusal | None = None,
    known: bool = True,
) -> StoredToken:
    return StoredToken(
        id=uuid4(),
        tenant_id=uuid4(),
        principal=program(Role.RESEARCHER) if known else None,
        refusal=refusal,
        digest=digest,
        previous_digest=previous,
        previous_valid=previous_valid,
        use_is_noted=True,
    )


def test_only_the_right_secret_is_accepted() -> None:
    lookup = new_lookup_id()
    current, previous, other = new_secret(lookup), new_secret(lookup), new_secret(lookup)
    now = stored_token(current.digest, previous.digest, previous_valid=True)
    later = stored_token(current.digest, previous.digest, previous_valid=False)

    assert check(read_token(current.text), now) is None
    assert check(read_token(previous.text), now) is None
    assert check(read_token(other.text), now) is TokenRefusal.UNKNOWN
    assert check(read_token(current.text), later) is None
    assert check(read_token(previous.text), later) is TokenRefusal.ROTATED


@pytest.mark.parametrize("refusal", list(TokenRefusal))
def test_the_state_of_a_token_is_told_only_to_who_has_its_secret(refusal: TokenRefusal) -> None:
    lookup = new_lookup_id()
    secret, other = new_secret(lookup), new_secret(lookup)
    stored = stored_token(secret.digest, refusal=refusal)

    assert check(read_token(secret.text), stored) is refusal
    assert check(read_token(other.text), stored) is TokenRefusal.UNKNOWN


def test_a_token_whose_person_has_no_role_is_refused() -> None:
    secret = new_secret(new_lookup_id())

    assert (
        check(read_token(secret.text), stored_token(secret.digest, known=False))
        is TokenRefusal.NO_ROLE
    )


# ----------------------------------------------------------------------- what a token may do
def test_what_a_token_can_be_given_is_exactly_this() -> None:
    """Adding a permission here opens it to programs. Everything that is not listed is closed."""
    assert {
        Permission.READ,
        Permission.MANAGE_PROJECTS,
        Permission.WRITE_LIBRARY,
        Permission.WRITE_CLAIMS,
    } == TOKEN_PERMISSIONS


@pytest.mark.parametrize("permission", sorted(set(Permission) - TOKEN_PERMISSIONS))
@pytest.mark.parametrize("role", list(Role))
def test_no_role_and_no_scope_gives_a_token_what_is_for_people(
    role: Role, permission: Permission
) -> None:
    """Also a token whose stored scopes somebody widened."""
    assert not is_allowed(program(role), ORGANIZATION, permission)
    with pytest.raises(PermissionDeniedError):
        authorize(program(role), ORGANIZATION, permission)


@pytest.mark.parametrize("role", list(Role))
@pytest.mark.parametrize("scope", sorted(TOKEN_PERMISSIONS))
def test_a_scope_narrows_the_role_and_never_widens_it(role: Role, scope: Permission) -> None:
    held = permissions_in(program(role, frozenset({scope})), ORGANIZATION)

    assert held == ROLE_PERMISSIONS[role] & {scope}


def test_a_token_is_good_for_its_organization_only() -> None:
    assert permissions_in(program(Role.ORG_ADMIN), uuid4()) == frozenset()


def test_only_a_person_passes_where_a_person_is_required() -> None:
    require_person(Principal(uuid4(), uuid4(), "Test User", {ORGANIZATION: Role.VIEWER}))
    with pytest.raises(PermissionDeniedError, match="API token"):
        require_person(program(Role.ORG_ADMIN))


def test_a_token_for_one_workspace_enters_no_other() -> None:
    workspace = uuid4()
    restricted = program(Role.ORG_ADMIN, workspace_id=workspace)

    assert restricted.may_enter(workspace)
    assert not restricted.may_enter(uuid4())
    assert program(Role.ORG_ADMIN).may_enter(uuid4())


# ----------------------------------------------------------------------------- new tokens
def test_new_scopes_must_be_possible_and_held() -> None:
    held = ROLE_PERMISSIONS[Role.VIEWER]

    assert clean_scopes([Permission.READ, Permission.READ], held) == {Permission.READ}
    with pytest.raises(InvalidInputError, match="at least one"):
        clean_scopes([], held)
    with pytest.raises(InvalidInputError, match="your role does not allow: write_claims"):
        clean_scopes([Permission.READ, Permission.WRITE_CLAIMS], held)
    with pytest.raises(InvalidInputError, match="can never have: manage_access"):
        clean_scopes([Permission.MANAGE_ACCESS], ALL_SCOPES)


def test_names_are_tidied_and_limited() -> None:
    assert clean_name("  nightly \n import ") == "nightly import"
    with pytest.raises(InvalidInputError, match="empty"):
        clean_name(" \t ")
    with pytest.raises(InvalidInputError, match="at most 80"):
        clean_name("n" * 81)


def test_the_state_of_a_token() -> None:
    now = datetime(2026, 12, 24, 12, tzinfo=UTC)

    def token(expires_at: datetime, revoked_at: datetime | None = None) -> ApiToken:
        return ApiToken(
            id=uuid4(),
            tenant_id=uuid4(),
            user_id=uuid4(),
            owner_name="Test User",
            organization_id=ORGANIZATION,
            workspace_id=None,
            name="nightly import",
            lookup_id="0123456789abcDEF",
            scopes=frozenset({Permission.READ}),
            created_at=now,
            secret_created_at=now,
            expires_at=expires_at,
            revoked_at=revoked_at,
        )

    assert token(now + timedelta(seconds=1)).state(now) is TokenState.ACTIVE
    assert token(now).state(now) is TokenState.EXPIRED
    assert token(now + timedelta(days=1), revoked_at=now).state(now) is TokenState.REVOKED
    assert token(now).shown_as == "riat_0123456789abcDEF"
