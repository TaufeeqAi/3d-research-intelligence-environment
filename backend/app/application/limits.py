"""How much one person, one tenant and one network address may ask of the API (ADR-034).

Two kinds of limit work together:

* a **quota** limits how often: so many requests of a class per minute or hour;
* a **place** limits how many at once: work that runs long holds a place until it has ended.

The rules are here, without a web framework or a server. Where the counts live is behind
:class:`LimitStore`: in this process, or in Redis when several API processes share them.

A quota is a bucket of ``amount`` requests that refills evenly over ``seconds`` (the generic
cell rate algorithm). One number per bucket is stored: the time at which it will be full again.
A person who was away can use the whole amount at once, and one who goes on without a pause gets
exactly ``amount`` per window. A counter per calendar minute would let twice as much through
around the full minute, and would refuse everybody until the minute is over.
"""

import hashlib
import hmac
import math
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Protocol

from app.domain.common.errors import DomainError
from app.domain.identity.models import Principal

MICROSECONDS = 1_000_000


class RequestClass(StrEnum):
    """What a request costs. Every operation of the API belongs to one (``app.api.classes``)."""

    READ = "reads"
    WRITE = "writes"
    # Reads that compute over a whole project, graph or file.
    SEARCH = "searches"
    # Requests that send a paper through ingestion.
    UPLOAD = "uploads"
    # Requests that call a model or its provider, or make a worker do so.
    MODEL = "model-work"
    EXPORT = "exports"
    # Answered without signing in, and limited by address.
    PUBLIC = "public"
    # Health checks: a load balancer that gets a refusal takes the server out of service.
    EXEMPT = "exempt"


# ------------------------------------------------------------------------------ the store
@dataclass(frozen=True, slots=True)
class Quota:
    amount: int
    seconds: int

    def __post_init__(self) -> None:
        if self.amount < 1 or self.seconds < 1:
            raise ValueError("a quota needs a positive amount and window")

    @property
    def window(self) -> int:
        return self.seconds * MICROSECONDS

    @property
    def step(self) -> int:
        """The time one request takes to come back. Whole microseconds, so that a store that
        calculates with floating point numbers agrees with one that does not."""
        return self.window // self.amount


@dataclass(frozen=True, slots=True)
class Bucket:
    key: str
    quota: Quota


@dataclass(frozen=True, slots=True)
class Level:
    """How full a bucket is."""

    remaining: int
    # Seconds until the bucket is full again.
    reset: float
    # Seconds until the next request is allowed; zero when it is allowed now.
    wait: float

    @classmethod
    def of(cls, full_at: int, now: int, quota: Quota) -> Level:
        used = max(0, full_at - now)
        return cls(
            remaining=max(0, (quota.window - used) // quota.step),
            reset=used / MICROSECONDS,
            wait=max(0, used + quota.step - quota.window) / MICROSECONDS,
        )


@dataclass(frozen=True, slots=True)
class Taken:
    """The answer of a store: whether every bucket had room, and the level of each."""

    allowed: bool
    levels: tuple[Level, ...]


@dataclass(frozen=True, slots=True)
class Place:
    """Something of which only ``limit`` may happen at once."""

    key: str
    limit: int


class NoPlaceError(Exception):
    """All places are taken. ``index`` says of which of the places asked for."""

    def __init__(self, index: int) -> None:
        super().__init__(index)
        self.index = index


class StoreUnavailableError(Exception):
    """The shared store does not answer."""


type Release = Callable[[], None]


class LimitStore(Protocol):
    def take(self, buckets: Sequence[Bucket]) -> Taken:
        """Take one request from every bucket, or from none when one of them is empty."""
        ...

    def hold(self, places: Sequence[Place]) -> Release:
        """Take one of every place, or none and raise :class:`NoPlaceError`. The returned
        function gives them back; it can be called from any thread and more than once."""
        ...

    def close(self) -> None: ...


# --------------------------------------------------------------------------------- refusals
class RateLimitedError(DomainError):
    """The caller has to wait. Nothing was done."""

    code = "rate_limited"

    def __init__(self, detail: str, *, retry_after: float, headers: Mapping[str, str]) -> None:
        super().__init__(detail)
        self.retry_after = max(1, math.ceil(retry_after))
        self.headers = headers


class TooManyAtOnceError(DomainError):
    """The caller has as much running as one person or tenant may."""

    code = "too_many_at_once"
    # Nobody knows when a place becomes free, so this is only when it makes sense to ask again.
    retry_after = 5


class ServerBusyError(DomainError):
    """This process has as much running as it can carry, whoever asked for it."""

    code = "server_busy"
    retry_after = 5


# ---------------------------------------------------------------------------------- the rules
@dataclass(frozen=True, slots=True)
class PerCaller:
    """The quotas of a class for one person and for everybody of their tenant together."""

    user: Quota
    tenant: Quota


@dataclass(frozen=True, slots=True)
class AtOnce:
    """The places of a class. ``process`` protects the threads and the memory that all
    tenants share, whichever tenant uses them up."""

    user: int
    tenant: int
    process: int


@dataclass(frozen=True, slots=True)
class Limits:
    quotas: Mapping[RequestClass, PerCaller]
    places: Mapping[RequestClass, AtOnce]
    # For one network address: requests without signing in, and failed attempts to sign in.
    public: Quota
    failed_sign_ins: Quota


# What the message calls a class.
_WORDS: Mapping[RequestClass, str] = {
    RequestClass.READ: "requests",
    RequestClass.WRITE: "changes",
    RequestClass.SEARCH: "searches and graph queries",
    RequestClass.UPLOAD: "uploads",
    RequestClass.MODEL: "questions and other requests to a model",
    RequestClass.EXPORT: "exports and downloads",
}


def _seconds(value: float) -> str:
    whole = max(1, math.ceil(value))
    return "1 second" if whole == 1 else f"{whole} seconds"


def rate_limit_headers(name: str, quota: Quota, level: Level) -> dict[str, str]:
    """The fields of the IETF draft "RateLimit header fields for HTTP": the quota ``q`` per
    window ``w``, what remains ``r`` and the seconds ``t`` until all of it is back."""
    return {
        "RateLimit-Policy": f'"{name}";q={quota.amount};w={quota.seconds}',
        "RateLimit": f'"{name}";r={level.remaining};t={math.ceil(level.reset)}',
    }


class RequestLimiter:
    """Decides whether a request may go on. Raises one of the refusals above when not."""

    def __init__(
        self,
        limits: Limits,
        store: LimitStore,
        *,
        process: LimitStore,
        address_key: bytes,
    ) -> None:
        """``process`` counts what this process alone can carry. ``address_key`` is the secret
        with which network addresses are hashed: without it, every IPv4 address could be tried
        until its hash is found."""
        self._limits = limits
        self._store = store
        self._process = process
        self._address_key = address_key

    # ------------------------------------------------------------------ people and tenants
    def admit(self, principal: Principal, kind: RequestClass) -> dict[str, str]:
        """Count a request of a signed-in person. Returns the header fields that say how much
        is left, of whichever of the two quotas is nearer to its end.

        The programs of a person, all API tokens together, have a count of their own: whoever
        floods the API with a stolen token must not be able to keep its owner from revoking it.
        """
        quotas = self._limits.quotas[kind]
        tenant, user = principal.tenant_id, f"{principal.user_id}"
        if principal.token is not None:
            user += ":programs"
        # Braces: in a Redis cluster the keys of one tenant live on one node, so that both can
        # be counted in one step.
        buckets = (
            Bucket(f"{{{tenant}}}:{kind}:user:{user}", quotas.user),
            Bucket(f"{{{tenant}}}:{kind}:tenant", quotas.tenant),
        )
        taken = self._store.take(buckets)
        names = (str(kind), f"{kind}-tenant")
        described = zip(names, buckets, taken.levels, strict=True)
        if taken.allowed:
            name, bucket, level = min(
                described, key=lambda one: one[2].remaining / one[1].quota.amount
            )
            return rate_limit_headers(name, bucket.quota, level)
        name, bucket, level = max(described, key=lambda one: one[2].wait)
        mine = "You have" if principal.token is None else "Your API tokens have"
        who = mine if bucket is buckets[0] else "Your organization has"
        window = "minute" if bucket.quota.seconds == 60 else "hour"
        raise RateLimitedError(
            f"{who} reached the limit of {bucket.quota.amount} {_WORDS[kind]} per {window}. "
            f"Try again in {_seconds(level.wait)}.",
            retry_after=level.wait,
            headers=rate_limit_headers(name, bucket.quota, level),
        )

    def hold(self, principal: Principal, kind: RequestClass) -> Release:
        """Take a place for work of this class, and give it back with the returned function."""
        at_once = self._limits.places.get(kind)
        if at_once is None:
            return _nothing
        try:
            free_process = self._process.hold([Place(f"process:{kind}", at_once.process)])
        except NoPlaceError as error:
            raise ServerBusyError(
                "The server is busy with other work of this kind. "
                f"Try again in {_seconds(ServerBusyError.retry_after)}."
            ) from error
        tenant = f"{{{principal.tenant_id}}}:{kind}:at-once"
        try:
            free_shared = self._store.hold(
                [
                    Place(f"{tenant}:user:{principal.user_id}", at_once.user),
                    Place(f"{tenant}:tenant", at_once.tenant),
                ]
            )
        except NoPlaceError as error:
            free_process()
            who, limit = (
                ("You already have", at_once.user)
                if error.index == 0
                else ("Your organization already has", at_once.tenant)
            )
            raise TooManyAtOnceError(
                f"{who} {limit} {_WORDS[kind]} running. Wait until one of them has ended."
            ) from error
        except BaseException:
            free_process()
            raise

        def release() -> None:
            free_process()
            free_shared()

        return release

    # -------------------------------------------------------------------------- addresses
    def _address(self, purpose: str, address: str) -> str:
        """The key of an address: personal data does not get into the store (SEC-RQ-1)."""
        digest = hmac.new(self._address_key, address.encode(), hashlib.sha256)
        return f"address:{purpose}:{digest.hexdigest()[:32]}"

    def _by_address(self, purpose: str, address: str, quota: Quota) -> dict[str, str]:
        taken = self._store.take([Bucket(self._address(purpose, address), quota)])
        [level] = taken.levels
        headers = rate_limit_headers(purpose, quota, level)
        if taken.allowed:
            return headers
        raise RateLimitedError(
            f"Too many requests from this network without a valid sign-in. "
            f"Try again in {_seconds(level.wait)}.",
            retry_after=level.wait,
            headers=headers,
        )

    def admit_public(self, address: str) -> dict[str, str]:
        """Count a request to a route that needs no sign-in."""
        return self._by_address("public", address, self._limits.public)

    def sign_in_failed(self, address: str) -> None:
        """Count a failed attempt to sign in, and refuse it when there were too many.

        Only failed ones are refused. A university or a company often has one address for
        everybody: if the address itself were locked, one person with a loop that sends a wrong
        token twice a second would lock out all others.
        """
        self._by_address("sign-in", address, self._limits.failed_sign_ins)

    def close(self) -> None:
        self._store.close()


def _nothing() -> None:
    """The release of a class without places."""


def scaled(quota: Quota, share: float) -> Quota:
    return Quota(max(1, math.floor(quota.amount * share)), quota.seconds)
